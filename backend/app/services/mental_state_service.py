"""3-Level Mental-State Intelligence Service.

Strictly separates:
- user_reported: what the user explicitly stated
- ai_inferred: gentle patterns inferred from text or VADER tone
- uncertain: what remains unknown or ambiguous

Never claims certainty or diagnoses a mental disorder.
"""
from __future__ import annotations

import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import (
    ConversationSummary,
    EmotionalObservation,
    MentalStateSnapshot,
    Message,
    ReportedSymptom,
    Trigger,
    utcnow,
)

# Optional VADER sentiment analyzer (gracefully absent if uninstalled)
try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer  # type: ignore

    _VADER: Any = SentimentIntensityAnalyzer()
except Exception:
    _VADER = None


def _find_matches(text: str, lexicon: Dict[str, List[str]]) -> List[Tuple[str, str]]:
    """Return list of (label, matched_evidence_phrase) skipping negated matches."""
    low = text.lower()
    found: List[Tuple[str, str]] = []
    for label, phrases in lexicon.items():
        for phrase in phrases:
            idx = low.find(phrase)
            if idx == -1:
                continue
            prefix = low[max(0, idx - 24):idx]
            if re.search(r"\b(?:not|no|never|without|don't|dont|doesn't|doesnt|didn't|didnt|hardly)\s+(?:\w+\s+){0,2}$", prefix):
                continue
            excerpt = text[max(0, idx - 18): min(len(text), idx + len(phrase) + 28)].strip()
            found.append((label, excerpt))
            break
    return found


EMOTION_LEXICON: Dict[str, List[str]] = {
    "anxiety": ["anxious", "anxiety", "worried", "worry", "panic", "nervous", "on edge", "scared", "uneasy", "dread"],
    "sadness": ["sad", "down", "low", "crying", "cry", "tearful", "depressed", "heartbroken", "grief", "unhappy"],
    "fear": ["afraid", "fear", "terrified", "frightened", "scared that"],
    "anger": ["angry", "furious", "mad", "irritated", "frustrated", "resentful"],
    "loneliness": ["lonely", "alone", "isolated", "no one understands", "nobody cares", "disconnected"],
    "guilt": ["guilty", "guilt", "ashamed", "shame", "my fault", "let everyone down", "blame myself"],
    "hopelessness": ["hopeless", "pointless", "nothing will change", "give up", "can't see a way"],
    "frustration": ["frustrated", "stuck", "fed up", "annoyed", "sick of"],
    "emotional_exhaustion": ["exhausted", "burned out", "burnt out", "drained", "empty", "numb", "worn out"],
    "calm": ["calm", "relieved", "peaceful", "grounded", "steady", "better today", "grateful"],
}

COGNITIVE_LEXICON: Dict[str, List[str]] = {
    "repetitive_worrying": ["keep worrying", "can't stop worrying", "cant stop worrying", "worry constantly", "racing thoughts"],
    "rumination": ["overthinking", "keep replaying", "can't stop thinking", "cant stop thinking", "stuck in my head"],
    "negative_thinking": ["worthless", "failure", "hate myself", "always mess up", "not good enough", "useless"],
    "catastrophic_thinking": ["what if", "worst case", "going to fail everything", "disaster", "ruined", "everything is falling apart"],
    "avoidance": ["avoiding", "putting off", "skipping", "scared to go", "can't face", "hiding from"],
    "intrusive_thoughts": ["intrusive thought", "unwanted thought", "thoughts keep popping"],
}

SYMPTOM_LEXICON: Dict[str, Tuple[str, List[str]]] = {
    "muscle_tension": ("physical", ["tight shoulders", "jaw clench", "muscle tension", "tense body", "stiff neck", "chest tight", "tightness"]),
    "racing_heart": ("physical", ["racing heart", "heart pounding", "palpitations", "heart racing"]),
    "restlessness": ("physical", ["restless", "can't sit still", "jittery", "fidgety", "keyed up"]),
    "fatigue": ("energy", ["tired", "fatigue", "exhausted", "no energy", "drained", "heavy body"]),
    "sleep_difficulties": ("sleep", ["insomnia", "can't sleep", "cant sleep", "trouble sleeping", "waking up at", "bad sleep", "sleepless"]),
    "dizziness": ("physical", ["dizzy", "dizziness", "lightheaded", "light-headed"]),
    "nausea": ("physical", ["nausea", "nauseous", "stomach upset", "butterflies"]),
    "headache": ("physical", ["headache", "migraine", "head hurts"]),
    "brain_fog": ("cognitive", ["brain fog", "can't focus", "cant focus", "hard to concentrate", "foggy"]),
}

TRIGGER_LEXICON: Dict[str, Tuple[str, List[str]]] = {
    "work_or_academic_pressure": ("pressure", ["exam", "exams", "study", "college", "deadline", "work", "boss", "job", "office", "assignment", "grades"]),
    "social_situations": ("social", ["friends", "social", "party", "crowd", "people judging", "presentation", "public speaking"]),
    "relationships": ("relationship", ["partner", "boyfriend", "girlfriend", "breakup", "family", "parents", "argument", "fight", "marriage"]),
    "night_time_worries": ("sleep", ["at night", "bedtime", "before sleep", "3 am", "2 am", "midnight", "lying awake"]),
    "uncertainty": ("cognitive", ["uncertain", "don't know what will happen", "future", "not knowing", "waiting for results"]),
    "memories": ("past", ["memory", "memories", "flashback", "reminds me of", "years ago", "childhood"]),
}

COPING_MENTIONS = [
    ("breathing", ["breathing", "deep breath", "sigh", "inhale", "exhale"]),
    ("walking", ["walk", "walked", "outside", "fresh air"]),
    ("grounding", ["grounding", "5-4-3-2-1", "sensory"]),
    ("talking_to_someone", ["talked to my friend", "called my", "spoke to my", "therapist", "counsellor"]),
    ("journaling", ["wrote it down", "journal", "journaling"]),
    ("exercise", ["gym", "yoga", "stretch", "workout", "run", "jog"]),
]

NEED_LISTENING_CUES = ["just listen", "just vent", "want to talk", "need to vent", "no advice", "don't fix"]
NEED_EDUCATION_CUES = ["why does", "what is", "explain", "understand why", "how does the nervous system", "is this normal"]


@dataclass
class MessageAnalysis:
    emotions: List[Dict[str, Any]] = field(default_factory=list)
    symptoms: List[Dict[str, Any]] = field(default_factory=list)
    triggers: List[Dict[str, Any]] = field(default_factory=list)
    cognitive_patterns: List[str] = field(default_factory=list)
    distress_estimate: Optional[float] = None  # 0..1
    distress_source: str = "uncertain"
    sentiment_score: Optional[float] = None  # -1..1 from VADER
    support_needs: List[str] = field(default_factory=list)
    safety_level: str = "SAFE"
    confidence: Optional[float] = None
    uncertainty_notes: List[str] = field(default_factory=list)
    evidence: Dict[str, List[str]] = field(default_factory=dict)
    wants_listening_only: bool = False
    coping_mentioned: List[str] = field(default_factory=list)


def analyze_message(
    text: str,
    *,
    safety_level: str = "SAFE",
    user_reported_distress: Optional[int] = None,  # 1..10 optional
    user_reported_mood: Optional[int] = None,  # 1..10 optional
) -> MessageAnalysis:
    """Level 1 analysis preserving explicit provenance, evidence excerpts, and uncertainty."""
    raw = (text or "").strip()
    low = raw.lower()
    analysis = MessageAnalysis(safety_level=safety_level)

    if not raw:
        analysis.uncertainty_notes.append("No text was provided to analyze.")
        return analysis

    # VADER polarity (auxiliary, never conclusive)
    if _VADER is not None:
        analysis.sentiment_score = round(float(_VADER.polarity_scores(raw)["compound"]), 3)

    # 1. Emotions
    emotion_matches = _find_matches(raw, EMOTION_LEXICON)
    for label, excerpt in emotion_matches:
        is_explicit = bool(re.search(r"\b(i feel|i am feeling|im feeling|feeling|i'm|im)\b", excerpt.lower()))
        analysis.emotions.append(
            {
                "emotion": label,
                "valence_score": analysis.sentiment_score,
                "provenance": "user_reported" if is_explicit else "ai_inferred",
                "evidence_excerpt": excerpt,
                "confidence": 0.72 if is_explicit else 0.55,
            }
        )
        analysis.evidence.setdefault("emotions", []).append(excerpt)

    # 2. Cognitive patterns
    cog_matches = _find_matches(raw, COGNITIVE_LEXICON)
    for label, excerpt in cog_matches:
        analysis.cognitive_patterns.append(label)
        analysis.evidence.setdefault("cognitive_patterns", []).append(excerpt)

    # 3. Physical/sleep/energy symptoms (explicitly user-reported when stated)
    sym_lexicon = {k: v[1] for k, v in SYMPTOM_LEXICON.items()}
    for label, excerpt in _find_matches(raw, sym_lexicon):
        category = SYMPTOM_LEXICON[label][0]
        analysis.symptoms.append(
            {
                "symptom_name": label,
                "category": category,
                "provenance": "user_reported",
                "evidence_excerpt": excerpt,
                "confidence": 0.78,
            }
        )
        analysis.evidence.setdefault("symptoms", []).append(excerpt)

    # 4. Triggers
    trig_lexicon = {k: v[1] for k, v in TRIGGER_LEXICON.items()}
    for label, excerpt in _find_matches(raw, trig_lexicon):
        analysis.triggers.append(
            {
                "label": label,
                "category": TRIGGER_LEXICON[label][0],
                "provenance": "ai_inferred",
                "evidence_excerpt": excerpt,
                "confidence": 0.6,
            }
        )
        analysis.evidence.setdefault("triggers", []).append(excerpt)

    # 5. Coping mentions
    analysis.coping_mentioned = [name for name, _ in _find_matches(raw, dict(COPING_MENTIONS))]

    # 6. Distress estimate (user-reported always wins over inference!)
    if user_reported_distress is not None:
        analysis.distress_estimate = round(max(0.0, min(1.0, user_reported_distress / 10.0)), 2)
        analysis.distress_source = "user_reported"
        analysis.confidence = 0.9
    elif user_reported_mood is not None:
        analysis.distress_estimate = round(max(0.0, min(1.0, (10 - user_reported_mood) / 9.0)), 2)
        analysis.distress_source = "user_reported"
        analysis.confidence = 0.85
    elif analysis.sentiment_score is not None or analysis.emotions or analysis.symptoms:
        base = max(0.0, -(analysis.sentiment_score or 0.0)) * 0.65
        base += min(0.25, 0.08 * len(analysis.symptoms))
        base += min(0.15, 0.06 * len(analysis.cognitive_patterns))
        if safety_level in ("CRITICAL", "HIGH"):
            base = max(base, 0.85)
        analysis.distress_estimate = round(min(1.0, base), 2)
        analysis.distress_source = "ai_inferred"
        analysis.confidence = 0.48
        analysis.uncertainty_notes.append(
            "Distress is roughly estimated from wording and may differ from how intensely you feel."
        )
    else:
        analysis.distress_estimate = None
        analysis.distress_source = "uncertain"
        analysis.confidence = 0.25
        analysis.uncertainty_notes.append(
            "Not enough emotional or symptom cues in this message to estimate distress."
        )

    # 7. Support needs
    if any(cue in low for cue in NEED_LISTENING_CUES):
        analysis.wants_listening_only = True
        analysis.support_needs.append("emotional_listening")
    if any(cue in low for cue in NEED_EDUCATION_CUES):
        analysis.support_needs.append("psychoeducation")
    if safety_level in ("CRITICAL", "HIGH"):
        analysis.support_needs.insert(0, "professional_support")
    else:
        emo_names = {e["emotion"] for e in analysis.emotions}
        sym_names = {s["symptom_name"] for s in analysis.symptoms}
        if emo_names & {"anxiety", "fear"} or "racing_heart" in sym_names:
            analysis.support_needs.extend(["grounding", "relaxation"])
        if analysis.cognitive_patterns:
            analysis.support_needs.append("cbt_activities")
        if sym_names & {"muscle_tension", "restlessness", "fatigue"}:
            analysis.support_needs.append("physical_activity")
        if "sleep_difficulties" in sym_names or any(t["label"] == "night_time_worries" for t in analysis.triggers):
            analysis.support_needs.append("psychoeducation")
        if not analysis.support_needs:
            analysis.support_needs.append("emotional_listening")
    # Preserve order, deduplicate
    analysis.support_needs = list(dict.fromkeys(analysis.support_needs))

    if len(raw.split()) < 4:
        analysis.uncertainty_notes.append("Short message — context may be incomplete.")
    if _VADER is None:
        analysis.uncertainty_notes.append("Sentiment analyzer (VADER) is unavailable in this environment.")
    analysis.uncertainty_notes.append("AI observations are tentative guesses from text, never a clinical diagnosis.")
    return analysis


async def persist_message_analysis(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    analysis: MessageAnalysis,
) -> MentalStateSnapshot:
    snapshot = MentalStateSnapshot(
        user_id=user_id,
        conversation_id=conversation_id,
        message_id=message_id,
        cognitive_patterns=analysis.cognitive_patterns,
        support_needs=analysis.support_needs,
        distress_estimate=analysis.distress_estimate,
        distress_source=analysis.distress_source,
        safety_level=analysis.safety_level,
        confidence=analysis.confidence,
        uncertainty_notes=analysis.uncertainty_notes,
        evidence_json=analysis.evidence,
    )
    db.add(snapshot)
    for emo in analysis.emotions:
        db.add(
            EmotionalObservation(
                user_id=user_id,
                conversation_id=conversation_id,
                emotion=emo["emotion"],
                valence_score=emo["valence_score"],
                provenance=emo["provenance"],
                evidence_excerpt=emo["evidence_excerpt"],
                confidence=emo["confidence"],
            )
        )
    # Once the user has explicitly confirmed a trigger, or added a symptom themselves, a later
    # AI guess with the exact same label should not be inserted as a second, competing row —
    # the profile view sorts by most-recent-first, so a fresh ai_inferred duplicate would be
    # shown ahead of the user's own confirmed entry instead of just being redundant with it.
    confirmed_trigger_labels = {
        row
        for row in (
            await db.scalars(
                select(Trigger.label).where(Trigger.user_id == user_id, Trigger.user_confirmed.is_(True))
            )
        ).all()
    }
    user_reported_symptom_names = {
        row
        for row in (
            await db.scalars(
                select(ReportedSymptom.symptom_name).where(
                    ReportedSymptom.user_id == user_id, ReportedSymptom.provenance == "user_reported"
                )
            )
        ).all()
    }

    for sym in analysis.symptoms:
        if sym["provenance"] != "user_reported" and sym["symptom_name"] in user_reported_symptom_names:
            continue
        db.add(
            ReportedSymptom(
                user_id=user_id,
                conversation_id=conversation_id,
                symptom_name=sym["symptom_name"],
                category=sym["category"],
                provenance=sym["provenance"],
                evidence_excerpt=sym["evidence_excerpt"],
                confidence=sym["confidence"],
            )
        )
    for trig in analysis.triggers:
        if trig["provenance"] != "user_reported" and trig["label"] in confirmed_trigger_labels:
            continue
        db.add(
            Trigger(
                user_id=user_id,
                conversation_id=conversation_id,
                label=trig["label"],
                category=trig["category"],
                provenance=trig["provenance"],
                evidence_excerpt=trig["evidence_excerpt"],
                confidence=trig["confidence"],
            )
        )
    await db.flush()
    return snapshot


async def update_session_summary(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> ConversationSummary:
    """Level 2 rolling summary built from structured session observations (avoids stuffing raw history forever)."""
    emotions = (
        await db.scalars(
            select(EmotionalObservation).where(EmotionalObservation.conversation_id == conversation_id)
        )
    ).all()
    symptoms = (
        await db.scalars(select(ReportedSymptom).where(ReportedSymptom.conversation_id == conversation_id))
    ).all()
    triggers = (await db.scalars(select(Trigger).where(Trigger.conversation_id == conversation_id))).all()
    snapshots = (
        await db.scalars(
            select(MentalStateSnapshot)
            .where(MentalStateSnapshot.conversation_id == conversation_id)
            .order_by(MentalStateSnapshot.created_at)
        )
    ).all()
    user_msgs = (
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.sender == "user")
            .order_by(Message.position)
        )
    ).all()

    emo_counts = Counter(e.emotion for e in emotions)
    sym_counts = Counter(s.symptom_name for s in symptoms)
    trig_counts = Counter(t.label for t in triggers)
    cog_counts = Counter(c for s in snapshots for c in (s.cognitive_patterns or []))

    top_emotions = [k for k, _ in emo_counts.most_common(5)]
    top_symptoms = [k for k, _ in sym_counts.most_common(5)]
    top_triggers = [k for k, _ in trig_counts.most_common(5)]
    main_concerns = list(dict.fromkeys([*top_emotions[:2], *[k for k, _ in cog_counts.most_common(2)]]))

    distress_vals = [s.distress_estimate for s in snapshots if s.distress_estimate is not None]
    session_changes: Optional[str] = None
    if len(distress_vals) >= 2:
        diff = distress_vals[-1] - distress_vals[0]
        if diff <= -0.15:
            session_changes = "Estimated distress eased slightly during this conversation."
        elif diff >= 0.15:
            session_changes = "Estimated distress appeared higher in later messages of this conversation."
        else:
            session_changes = "Estimated distress stayed relatively steady during this conversation."

    coping: List[str] = []
    open_questions: List[str] = []
    for msg in user_msgs:
        low = msg.content.lower()
        for name, cues in COPING_MENTIONS:
            if any(c in low for c in cues) and name not in coping:
                coping.append(name)
        if "?" in msg.content:
            open_questions.append(msg.content.strip()[:160])

    parts = []
    if top_emotions:
        parts.append("Themes noticed: " + ", ".join(e.replace("_", " ") for e in top_emotions) + ".")
    if top_symptoms:
        parts.append("User-reported physical/sleep cues: " + ", ".join(s.replace("_", " ") for s in top_symptoms) + ".")
    if top_triggers:
        parts.append("Possible triggers mentioned: " + ", ".join(t.replace("_", " ") for t in top_triggers) + ".")
    if session_changes:
        parts.append(session_changes)
    summary_text = " ".join(parts) or "Early conversation — not enough themes yet to summarize."

    existing = await db.scalar(
        select(ConversationSummary).where(ConversationSummary.conversation_id == conversation_id)
    )
    if existing is None:
        existing = ConversationSummary(
            conversation_id=conversation_id,
            user_id=user_id,
            summary_text=summary_text,
        )
        db.add(existing)
    existing.summary_text = summary_text
    existing.main_concerns = main_concerns
    existing.recurring_emotions = top_emotions
    existing.important_triggers = top_triggers
    existing.reported_symptoms = top_symptoms
    existing.session_changes = session_changes
    existing.coping_strategies = coping
    existing.open_questions = open_questions[-3:]
    existing.updated_at = utcnow()
    await db.flush()
    return existing


async def build_longitudinal_profile(db: AsyncSession, user_id: uuid.UUID) -> Dict[str, Any]:
    """Level 3 user-facing mental-state profile with full provenance transparency."""
    emotions = (
        await db.scalars(
            select(EmotionalObservation)
            .where(EmotionalObservation.user_id == user_id)
            .order_by(desc(EmotionalObservation.created_at))
            .limit(100)
        )
    ).all()
    symptoms = (
        await db.scalars(
            select(ReportedSymptom)
            .where(ReportedSymptom.user_id == user_id)
            .order_by(desc(ReportedSymptom.created_at))
            .limit(100)
        )
    ).all()
    triggers = (
        await db.scalars(
            select(Trigger).where(Trigger.user_id == user_id).order_by(desc(Trigger.created_at)).limit(100)
        )
    ).all()
    snapshots = (
        await db.scalars(
            select(MentalStateSnapshot)
            .where(MentalStateSnapshot.user_id == user_id)
            .order_by(desc(MentalStateSnapshot.created_at))
            .limit(50)
        )
    ).all()
    summaries = (
        await db.scalars(
            select(ConversationSummary)
            .where(ConversationSummary.user_id == user_id)
            .order_by(desc(ConversationSummary.updated_at))
            .limit(10)
        )
    ).all()

    return {
        "disclaimer": (
            "These items reflect a mix of what you reported directly and tentative AI inferences from text. "
            "They are not a diagnosis. You can edit or delete any item below."
        ),
        "emotion_counts": dict(Counter(e.emotion for e in emotions).most_common(10)),
        "recent_emotions": [
            {
                "observation_id": str(e.observation_id),
                "emotion": e.emotion,
                "provenance": e.provenance,
                "evidence_excerpt": e.evidence_excerpt,
                "confidence": e.confidence,
                "created_at": e.created_at.isoformat(),
            }
            for e in emotions[:20]
        ],
        "reported_symptoms": [
            {
                "symptom_id": str(s.symptom_id),
                "symptom_name": s.symptom_name,
                "category": s.category,
                "intensity": s.intensity,
                "provenance": s.provenance,
                "evidence_excerpt": s.evidence_excerpt,
                "notes": s.notes,
                "created_at": s.created_at.isoformat(),
            }
            for s in symptoms[:30]
        ],
        "triggers": [
            {
                "trigger_id": str(t.trigger_id),
                "label": t.label,
                "category": t.category,
                "provenance": t.provenance,
                "user_confirmed": t.user_confirmed,
                "evidence_excerpt": t.evidence_excerpt,
                "created_at": t.created_at.isoformat(),
            }
            for t in triggers[:30]
        ],
        "recent_cognitive_patterns": dict(
            Counter(c for s in snapshots for c in (s.cognitive_patterns or [])).most_common(8)
        ),
        "recent_support_needs": dict(
            Counter(n for s in snapshots for n in (s.support_needs or [])).most_common(8)
        ),
        "session_summaries": [
            {
                "summary_id": str(sm.summary_id),
                "conversation_id": str(sm.conversation_id),
                "summary_text": sm.summary_text,
                "main_concerns": sm.main_concerns,
                "recurring_emotions": sm.recurring_emotions,
                "important_triggers": sm.important_triggers,
                "reported_symptoms": sm.reported_symptoms,
                "coping_strategies": sm.coping_strategies,
                "updated_at": sm.updated_at.isoformat(),
            }
            for sm in summaries
        ],
    }
