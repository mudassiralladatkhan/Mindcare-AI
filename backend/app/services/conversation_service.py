"""Conversation Engine combining Natural Dialogue + 3-Level Mental-State Intelligence.

Executes the 11-step support workflow:
1. Receive user message
2. Analyze message and context (Level 1)
3. Update mental-state profile
4. Evaluate safety independently (crisis ALWAYS wins — LLM never overrides)
5. Identify current support needs
6. Retrieve relevant reviewed resources (RAG)
7. Select an appropriate support approach (permission-first, or listen-only)
8. Generate natural-language response (LLM provider with fallback + safety check)
9. Ask permission before starting an optional exercise
10. Collect feedback via /api/v2/support/feedback
11. Update session summary & progress records (Level 2/3)
"""
from __future__ import annotations

import json
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from datetime import timedelta

from app.models.entities import (
    ConsentRecord,
    Conversation,
    ConversationSummary,
    CrisisEvent,
    Message,
    User,
    utcnow,
)
from app.services.crisis_service import evaluate_safety
from app.services.llm_providers import LLMGateway, SYSTEM_INSTRUCTION
from app.services.mental_state_service import (
    MessageAnalysis,
    analyze_message,
    persist_message_analysis,
    update_session_summary,
)
from app.services.output_safety import SAFETY_LINE, validate_llm_output
from app.services.recommendation_service import recommend_support

RECENT_WINDOW = 10


def _build_rule_reply(
    text: str,
    analysis: MessageAnalysis,
    recommendation: Dict[str, Any],
    turn_number: int,
) -> str:
    """Empathetic, non-robotic fallback reply used when no external LLM is configured or allowed."""
    low = text.lower()
    if any(g in low for g in ("hi", "hello", "hey")) and len(text.split()) <= 4:
        return (
            "Hi, I'm glad you reached out. You can talk freely here about whatever is on your mind — "
            "no forms, no right or wrong way to start.\n\nHow are things feeling for you today?"
        )

    parts: List[str] = []
    if analysis.emotions:
        emo_words = ", ".join(e["emotion"].replace("_", " ") for e in analysis.emotions[:2])
        parts.append(f"It sounds like you're carrying a lot of {emo_words} right now, and I'm really glad you put that into words.")
    elif analysis.symptoms:
        sym_words = ", ".join(s["symptom_name"].replace("_", " ") for s in analysis.symptoms[:2])
        parts.append(f"Noticing {sym_words} can be really draining, especially when it keeps coming up.")
    else:
        parts.append("Thank you for sharing that with me. I'm listening carefully.")

    if analysis.symptoms and any(s["category"] == "physical" for s in analysis.symptoms):
        parts.append(
            "One gentle note: if any physical symptom feels new, unusually strong, or keeps returning, "
            "please consider getting it checked by a doctor too."
        )

    if analysis.wants_listening_only:
        parts.append("I won't rush you with exercises or advice. Tell me as much or as little as you'd like — what part feels heaviest right now?")
        return "\n\n".join(parts)

    if recommendation.get("mode") == "offer_exercise" and recommendation.get("intervention"):
        iv = recommendation["intervention"]
        parts.append(
            f"Since you mentioned {', '.join(e['emotion'].replace('_', ' ') for e in analysis.emotions[:1]) or 'what you are going through'}, "
            f"would you like to try a short optional practice called **{iv['title']}** ({iv['duration_mins']} min), "
            "or would you prefer to just keep talking first?"
        )
    elif recommendation.get("mode") == "offer_education" and recommendation.get("resource"):
        res = recommendation["resource"]
        parts.append(
            f"I also have a short reviewed guide that relates to this: **{res['title']}**. "
            "No pressure to open it — tell me what feels most useful right now."
        )
    else:
        followups = [
            "What feels like the hardest part of this right now?",
            "Has anything small made today even slightly easier, or what's been adding the most weight?",
            "If you want to stay with this topic, when did you first start noticing it?",
        ]
        parts.append(followups[turn_number % len(followups)])

    return "\n\n".join(parts)


def _build_system_context(
    summary: Optional[ConversationSummary],
    analysis: MessageAnalysis,
    recommendation: Dict[str, Any],
) -> str:
    """Data-minimized context sent to the LLM (summary + current cues, never unrestricted personal records)."""
    lines = [SYSTEM_INSTRUCTION, "\n--- Context for this turn (tentative; never state as a diagnosis) ---"]
    if summary and summary.summary_text:
        lines.append(f"Session summary so far: {summary.summary_text}")
    if analysis.emotions:
        emo_desc = ", ".join(f"{e['emotion']} ({e['provenance']})" for e in analysis.emotions[:4])
        lines.append(f"Emotions noticed: {emo_desc}")
    if analysis.symptoms:
        lines.append(f"User-reported physical/sleep cues: {', '.join(s['symptom_name'] for s in analysis.symptoms[:4])}")
    if analysis.cognitive_patterns:
        lines.append(f"Possible thinking patterns: {', '.join(analysis.cognitive_patterns[:3])}")
    if analysis.triggers:
        lines.append(f"Possible triggers: {', '.join(t['label'] for t in analysis.triggers[:3])}")
    if analysis.wants_listening_only:
        lines.append("User preference: just listen — do NOT suggest exercises or unsolicited advice.")
    elif recommendation.get("intervention"):
        iv = recommendation["intervention"]
        lines.append(
            f"Optional suggestion available (ask permission before walking through it): {iv['title']} ({iv['duration_mins']} min)."
        )
    if recommendation.get("resource"):
        res = recommendation["resource"]
        lines.append(f"Optional reviewed guide: \"{res['title']}\" ({res['source_org']}).")
    return "\n".join(lines)


async def _latest_external_consent(db: AsyncSession, user_id: uuid.UUID) -> bool:
    rec = await db.scalar(
        select(ConsentRecord)
        .where(ConsentRecord.user_id == user_id)
        .order_by(desc(ConsentRecord.recorded_at))
        .limit(1)
    )
    return bool(rec and rec.external_llm_consent)


# How long a CRITICAL/HIGH moment keeps softer follow-up messages escalated to HIGH. Using the
# conversation's permanent crisis_flagged flag for this (as before) meant that flag, once set,
# never clears, so every later message in that conversation — even "I'm doing better today" —
# would be escalated forever. crisis_flagged itself is left untouched: it still marks the whole
# conversation for clinician review, which should stay permanent.
RECENT_CRISIS_WINDOW = timedelta(minutes=30)


async def _recent_crisis_active(db: AsyncSession, conversation_id: uuid.UUID) -> bool:
    cutoff = utcnow() - RECENT_CRISIS_WINDOW
    row = await db.scalar(
        select(CrisisEvent.event_id)
        .where(
            CrisisEvent.conversation_id == conversation_id,
            CrisisEvent.level.in_(("CRITICAL", "HIGH")),
            CrisisEvent.created_at >= cutoff,
        )
        .limit(1)
    )
    return row is not None


async def _recent_messages(db: AsyncSession, conversation_id: uuid.UUID) -> Tuple[List[Dict[str, str]], int]:
    rows = (
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(desc(Message.position))
            .limit(RECENT_WINDOW)
        )
    ).all()
    ordered = list(reversed(rows))
    history = [
        {"role": "assistant" if r.sender == "assistant" else "user", "content": r.content}
        for r in ordered
        if r.sender in ("user", "assistant")
    ]
    next_pos = (ordered[-1].position + 1) if ordered else 1
    return history, next_pos


def _public_analysis(analysis: MessageAnalysis) -> Dict[str, Any]:
    """User-facing analysis (keeps provenance & uncertainty transparent; no disease probabilities!)."""
    return {
        "emotions": [
            {"emotion": e["emotion"], "provenance": e["provenance"], "evidence": e["evidence_excerpt"]}
            for e in analysis.emotions
        ],
        "symptoms": [
            {"symptom": s["symptom_name"], "category": s["category"], "provenance": s["provenance"]}
            for s in analysis.symptoms
        ],
        "triggers": [
            {"label": t["label"], "provenance": t["provenance"]}
            for t in analysis.triggers
        ],
        "cognitive_patterns": analysis.cognitive_patterns,
        "support_needs": analysis.support_needs,
        "distress_source": analysis.distress_source,
        "distress_estimate": analysis.distress_estimate,
        "uncertainty_notes": analysis.uncertainty_notes,
        "safety_level": analysis.safety_level,
    }


async def prepare_turn(
    db: AsyncSession,
    *,
    user: User,
    conversation: Conversation,
    text: str,
    mood_score: Optional[int] = None,
    distress_score: Optional[int] = None,
) -> Dict[str, Any]:
    history, next_pos = await _recent_messages(db, conversation.conversation_id)
    recent_crisis_active = await _recent_crisis_active(db, conversation.conversation_id)
    safety = evaluate_safety(
        text,
        mood_score=mood_score,
        recent_crisis_active=recent_crisis_active,
        country_code=user.country_code,
    )
    analysis = analyze_message(
        text,
        safety_level=safety.level,
        user_reported_distress=distress_score,
        user_reported_mood=mood_score,
    )

    user_msg = Message(
        conversation_id=conversation.conversation_id,
        position=next_pos,
        sender="user",
        content=text,
        metadata_json={"mood_score": mood_score, "distress_score": distress_score},
    )
    db.add(user_msg)
    await db.flush()

    await persist_message_analysis(
        db,
        user_id=user.user_id,
        conversation_id=conversation.conversation_id,
        message_id=user_msg.message_id,
        analysis=analysis,
    )

    if safety.level in ("CRITICAL", "HIGH", "CHECK_IN"):
        if safety.level in ("CRITICAL", "HIGH"):
            conversation.crisis_flagged = True
        db.add(
            CrisisEvent(
                user_id=user.user_id,
                conversation_id=conversation.conversation_id,
                source="chat",
                category=safety.category or "SELF",
                level=safety.level,
                trigger_type=safety.kind or "RULE",
                trigger_text=safety.trigger_text or text[:240],
            )
        )

    conversation.message_count = next_pos
    conversation.updated_at = utcnow()
    if conversation.title == "New conversation" and text.strip():
        conversation.title = text.strip()[:60]

    summary = await db.scalar(
        select(ConversationSummary).where(ConversationSummary.conversation_id == conversation.conversation_id)
    )
    recommendation = await recommend_support(
        db,
        user_id=user.user_id,
        message_text=text,
        analysis=analysis,
        safety_level=safety.level,
    )
    fallback_text = (
        safety.alert["message"]
        if safety.detected and safety.alert
        else safety.sensitive_response
        if safety.sensitive_response
        else _build_rule_reply(text, analysis, recommendation, next_pos)
    )

    return {
        "user_msg": user_msg,
        "next_pos": next_pos + 1,
        "history": [*history, {"role": "user", "content": text}],
        "safety": safety,
        "analysis": analysis,
        "summary": summary,
        "recommendation": recommendation,
        "fallback_text": fallback_text,
    }


async def finalize_assistant_message(
    db: AsyncSession,
    *,
    user: User,
    conversation: Conversation,
    prep: Dict[str, Any],
    reply_text: str,
    provider: str,
    model_name: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> Tuple[Message, ConversationSummary]:
    safety = prep["safety"]
    recommendation = prep["recommendation"]
    analysis = prep["analysis"]

    assistant_msg = Message(
        conversation_id=conversation.conversation_id,
        position=prep["next_pos"],
        sender="assistant",
        content=reply_text,
        provider=provider,
        model_name=model_name,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        metadata_json={
            "recommendation": recommendation,
            "analysis": _public_analysis(analysis),
            "safety_level": safety.level,
            "alert": safety.alert,
            "helplines": safety.helplines if safety.level != "SAFE" else [],
        },
    )
    db.add(assistant_msg)
    conversation.message_count = prep["next_pos"]
    conversation.updated_at = utcnow()
    user.last_active = utcnow()
    await db.flush()

    summary = await update_session_summary(db, user_id=user.user_id, conversation_id=conversation.conversation_id)
    await db.commit()
    return assistant_msg, summary


async def process_turn(
    db: AsyncSession,
    llm_gateway: LLMGateway,
    *,
    user: User,
    conversation: Conversation,
    text: str,
    preferred_provider: Optional[str] = None,
    mood_score: Optional[int] = None,
    distress_score: Optional[int] = None,
) -> Dict[str, Any]:
    prep = await prepare_turn(
        db, user=user, conversation=conversation, text=text, mood_score=mood_score, distress_score=distress_score
    )
    safety = prep["safety"]

    # Safety & sensitive topics ALWAYS bypass ordinary LLM generation
    if safety.detected or safety.sensitive_response:
        reply_text = prep["fallback_text"]
        provider, model_name, p_tok, c_tok = "safety", "deterministic-rules", 0, 0
    else:
        ext_consent = await _latest_external_consent(db, user.user_id)
        chosen = llm_gateway.build_provider(
            preferred=preferred_provider,
            external_consent=ext_consent,
            fallback_text=prep["fallback_text"],
            user_key=str(user.user_id),
        )
        system_prompt = _build_system_context(prep["summary"], prep["analysis"], prep["recommendation"])
        try:
            resp = await chosen.generate(prep["history"], system_prompt)
            problem = validate_llm_output(resp.text)
            if problem:
                reply_text = prep["fallback_text"] + ("\n\n" + SAFETY_LINE if "self-harm" in problem else "")
                provider, model_name, p_tok, c_tok = "rules", "safety-fallback", 0, 0
            else:
                reply_text = resp.text
                provider, model_name = resp.provider, resp.model
                p_tok, c_tok = resp.prompt_tokens, resp.completion_tokens
        except Exception:
            reply_text = prep["fallback_text"]
            provider, model_name, p_tok, c_tok = "rules", "rule-based-v2", 0, 0

    assistant_msg, summary = await finalize_assistant_message(
        db,
        user=user,
        conversation=conversation,
        prep=prep,
        reply_text=reply_text,
        provider=provider,
        model_name=model_name,
        prompt_tokens=p_tok,
        completion_tokens=c_tok,
    )
    return {
        "conversation_id": str(conversation.conversation_id),
        "message_id": str(assistant_msg.message_id),
        "reply": reply_text,
        "provider": provider,
        "model": model_name,
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "safety": {
            "level": safety.level,
            "alert": safety.alert,
            "helplines": safety.helplines if safety.level != "SAFE" else [],
            "sensitive_topic": safety.sensitive_topic,
            "context_note": safety.context_note,
        },
        "analysis": _public_analysis(prep["analysis"]),
        "recommendation": prep["recommendation"],
        "summary": {
            "summary_text": summary.summary_text,
            "main_concerns": summary.main_concerns,
            "recurring_emotions": summary.recurring_emotions,
            "important_triggers": summary.important_triggers,
            "reported_symptoms": summary.reported_symptoms,
            "session_changes": summary.session_changes,
            "coping_strategies": summary.coping_strategies,
        },
    }


async def stream_turn(
    db: AsyncSession,
    llm_gateway: LLMGateway,
    *,
    user: User,
    conversation: Conversation,
    text: str,
    preferred_provider: Optional[str] = None,
    mood_score: Optional[int] = None,
    distress_score: Optional[int] = None,
) -> AsyncIterator[str]:
    """Yield Server-Sent Events (SSE) chunks while guaranteeing safety cannot be bypassed."""
    prep = await prepare_turn(
        db, user=user, conversation=conversation, text=text, mood_score=mood_score, distress_score=distress_score
    )
    safety = prep["safety"]

    meta = {
        "type": "meta",
        "conversation_id": str(conversation.conversation_id),
        "safety": {
            "level": safety.level,
            "alert": safety.alert,
            "helplines": safety.helplines if safety.level != "SAFE" else [],
            "sensitive_topic": safety.sensitive_topic,
            "context_note": safety.context_note,
        },
        "analysis": _public_analysis(prep["analysis"]),
        "recommendation": prep["recommendation"],
    }
    yield f"data: {json.dumps(meta)}\n\n"

    collected: List[str] = []
    provider_name, model_name = "safety", "deterministic-rules"
    p_tok, c_tok = 0, 0

    if safety.detected or safety.sensitive_response:
        reply_text = prep["fallback_text"]
        yield f"data: {json.dumps({'type': 'delta', 'delta': reply_text, 'provider': provider_name})}\n\n"
    else:
        ext_consent = await _latest_external_consent(db, user.user_id)
        chosen = llm_gateway.build_provider(
            preferred=preferred_provider,
            external_consent=ext_consent,
            fallback_text=prep["fallback_text"],
            user_key=str(user.user_id),
        )
        provider_name, model_name = chosen.name, chosen.model
        system_prompt = _build_system_context(prep["summary"], prep["analysis"], prep["recommendation"])
        try:
            async for chunk in chosen.stream(prep["history"], system_prompt):
                if chunk.delta:
                    collected.append(chunk.delta)
                    yield f"data: {json.dumps({'type': 'delta', 'delta': chunk.delta, 'provider': chunk.provider})}\n\n"
                if chunk.done:
                    p_tok, c_tok = chunk.prompt_tokens, chunk.completion_tokens
            reply_text = "".join(collected).strip() or prep["fallback_text"]
            problem = validate_llm_output(reply_text)
            if problem:
                reply_text = prep["fallback_text"] + ("\n\n" + SAFETY_LINE if "self-harm" in problem else "")
                provider_name, model_name = "rules", "safety-fallback"
                yield f"data: {json.dumps({'type': 'replace', 'content': reply_text, 'reason': 'Safety filter replaced response.'})}\n\n"
        except Exception:
            reply_text = prep["fallback_text"]
            provider_name, model_name = "rules", "rule-based-v2"
            yield f"data: {json.dumps({'type': 'replace', 'content': reply_text, 'reason': 'Fallback used.'})}\n\n"

    assistant_msg, summary = await finalize_assistant_message(
        db,
        user=user,
        conversation=conversation,
        prep=prep,
        reply_text=reply_text,
        provider=provider_name,
        model_name=model_name,
        prompt_tokens=p_tok,
        completion_tokens=c_tok,
    )
    done_payload = {
        "type": "done",
        "message_id": str(assistant_msg.message_id),
        "provider": provider_name,
        "model": model_name,
        "summary": {
            "summary_text": summary.summary_text,
            "main_concerns": summary.main_concerns,
            "recurring_emotions": summary.recurring_emotions,
            "important_triggers": summary.important_triggers,
            "reported_symptoms": summary.reported_symptoms,
            "session_changes": summary.session_changes,
            "coping_strategies": summary.coping_strategies,
        },
    }
    yield f"data: {json.dumps(done_payload)}\n\n"
