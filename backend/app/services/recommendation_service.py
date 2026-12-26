"""Permission-First Support Recommendation Engine.

Knows when to simply listen instead of pushing an exercise.
Avoids overwhelming the user: recommends at most ONE tailored exercise/resource option at a time,
explains why it fits, respects previous feedback, and asks permission before starting.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import Intervention, ResourceFeedback
from app.services.mental_state_service import MessageAnalysis
from app.services.rag_service import retrieve_resources


async def _feedback_scores(db: AsyncSession, user_id: uuid.UUID) -> Dict[str, float]:
    rows = (await db.scalars(select(ResourceFeedback).where(ResourceFeedback.user_id == user_id))).all()
    weights = {"VERY_HELPFUL": 2.0, "SOMEWHAT_HELPFUL": 1.0, "NEUTRAL": 0.0, "NOT_HELPFUL": -2.0, "NOT_NOW": -0.5}
    scores: Dict[str, float] = {}
    for row in rows:
        if row.intervention_id:
            scores[row.intervention_id] = scores.get(row.intervention_id, 0.0) + weights.get(row.helpfulness, 0.0)
    return scores


async def recommend_support(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    message_text: str,
    analysis: MessageAnalysis,
    safety_level: str,
) -> Dict[str, Any]:
    """Return a single permission-first recommendation (or listen-only guidance)."""
    if safety_level in ("CRITICAL", "HIGH"):
        return {
            "mode": "safety_first",
            "reason": "Safety comes first right now — pausing exercises to focus on immediate human support.",
            "ask_permission": False,
            "intervention": None,
            "resource": None,
        }

    # Listen first when user asks to vent OR is just opening up with low cues
    if analysis.wants_listening_only:
        return {
            "mode": "listen_only",
            "reason": "You asked to be heard without jumping straight into advice or exercises.",
            "ask_permission": False,
            "intervention": None,
            "resource": None,
        }

    tags: List[str] = list(analysis.support_needs)
    tags.extend(e["emotion"] for e in analysis.emotions)
    tags.extend(analysis.cognitive_patterns)
    tags.extend(s["symptom_name"] for s in analysis.symptoms)
    tags.extend(t["label"] for t in analysis.triggers)

    resources = await retrieve_resources(db, message_text, tags=tags, limit=2)
    top_resource = resources[0] if resources else None

    # Choose at most ONE intervention when actionable needs exist
    category_priority: List[str] = []
    if "grounding" in analysis.support_needs or "relaxation" in analysis.support_needs:
        category_priority.extend(["BREATHING", "GROUNDING"])
    if "cbt_activities" in analysis.support_needs:
        category_priority.append("CBT")
    if "physical_activity" in analysis.support_needs:
        category_priority.append("MOVEMENT")

    if not category_priority and not top_resource:
        return {
            "mode": "listen_only",
            "reason": "Listening and understanding more first before suggesting an exercise.",
            "ask_permission": False,
            "intervention": None,
            "resource": None,
        }

    chosen_intervention: Optional[Dict[str, Any]] = None
    if category_priority:
        fb_scores = await _feedback_scores(db, user_id)
        interventions = (await db.scalars(select(Intervention))).all()
        ranked = []
        for item in interventions:
            base = 0.0
            if item.category in category_priority:
                base += 4.0 - category_priority.index(item.category) * 0.5
            need_overlap = len(set(item.target_needs or []) & set(tags))
            base += need_overlap * 1.2
            # Adjust gently by user's past feedback
            base += fb_scores.get(item.intervention_id, 0.0)
            ranked.append((base, item))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        if ranked and ranked[0][0] > 0:
            best = ranked[0][1]
            chosen_intervention = {
                "intervention_id": best.intervention_id,
                "title": best.title,
                "category": best.category,
                "duration_mins": best.duration_mins,
                "description": best.description,
                "steps": best.steps_json,
                "rationale": best.rationale,
                "caution": best.caution,
                "evidence_status": best.evidence_status,
                "breathing": best.breathing_json,
            }

    if chosen_intervention:
        why_parts = []
        if analysis.emotions:
            why_parts.append(f"you mentioned {analysis.emotions[0]['emotion'].replace('_', ' ')}")
        if analysis.symptoms:
            why_parts.append(f"{analysis.symptoms[0]['symptom_name'].replace('_', ' ')}")
        if analysis.cognitive_patterns:
            why_parts.append(f"{analysis.cognitive_patterns[0].replace('_', ' ')}")
        because = ", ".join(why_parts) if why_parts else "what you shared"
        reason = (
            f"Suggested as an optional {chosen_intervention['duration_mins']}-minute practice because {because}. "
            "You are free to skip it, stop early, or pick another option."
        )
        return {
            "mode": "offer_exercise",
            "reason": reason,
            "ask_permission": True,
            "permission_prompt": f"Would you like to try \"{chosen_intervention['title']}\" ({chosen_intervention['duration_mins']} min), or would you rather just keep talking?",
            "intervention": chosen_intervention,
            "resource": top_resource,
        }

    return {
        "mode": "offer_education",
        "reason": "Sharing one optional reviewed guide that relates to what you asked about.",
        "ask_permission": True,
        "permission_prompt": f"If it helps, I can share a short guide: \"{top_resource['title']}\".",
        "intervention": None,
        "resource": top_resource,
    }
