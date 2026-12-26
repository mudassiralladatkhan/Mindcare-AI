"""Progress, Daily Mood Tracking, Data Export & Account Erasure API."""
from __future__ import annotations

from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, select

from app.api.deps import ConsentedUser, CurrentUser, DB
from app.core.audit import record_audit
from app.models.entities import (
    AssessmentResult,
    Conversation,
    ConversationSummary,
    EmotionalObservation,
    InterventionSession,
    Message,
    MoodEntry,
    ProgressRecord,
    ReportedSymptom,
    ResourceFeedback,
    Trigger,
    User,
)
from app.services.crisis_service import evaluate_safety
from app.services.progress_service import build_progress_overview

router = APIRouter(prefix="/api/v2/progress", tags=["progress"])


class MoodEntryIn(BaseModel):
    entry_date: date
    mood_score: int = Field(ge=1, le=10)
    distress_score: Optional[int] = Field(None, ge=1, le=10)
    energy_level: Optional[str] = Field(None, pattern="^(LOW|MEDIUM|HIGH)$")
    sleep_hours: Optional[float] = Field(None, ge=0, le=24)
    sleep_quality: Optional[str] = Field(None, max_length=32)
    stress_level: Optional[int] = Field(None, ge=1, le=5)
    functioning_score: Optional[int] = Field(None, ge=1, le=5)
    activities: List[str] = Field(default_factory=list, max_length=25)
    reflection_note: Optional[str] = Field(None, max_length=5000)


@router.get("/overview")
async def overview(user: CurrentUser, db: DB, local_date: Optional[date] = None):
    # Pass the caller's own local calendar date when known (the browser already knows this,
    # the same way it supplies entry_date when logging a mood). Without it, "today" was always
    # the server's own date, which can be a different calendar day than the user's for anyone
    # not in the server's timezone — e.g. a late-night entry that should extend a streak could
    # instead be seen as "yesterday" by the server and break it.
    return await build_progress_overview(db, user.user_id, today=local_date)


@router.get("/moods")
async def list_moods(user: CurrentUser, db: DB, limit: int = 90):
    rows = (
        await db.scalars(
            select(MoodEntry)
            .where(MoodEntry.user_id == user.user_id)
            .order_by(desc(MoodEntry.entry_date), desc(MoodEntry.created_at))
            .limit(min(max(limit, 1), 366))
        )
    ).all()
    return {
        "entries": [
            {
                "entry_id": str(r.entry_id),
                "entry_date": r.entry_date.isoformat(),
                "mood_score": r.mood_score,
                "distress_score": r.distress_score,
                "energy_level": r.energy_level,
                "sleep_hours": r.sleep_hours,
                "sleep_quality": r.sleep_quality,
                "stress_level": r.stress_level,
                "functioning_score": r.functioning_score,
                "activities": r.activities,
                "reflection_note": r.reflection_note,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.post("/moods", status_code=201)
async def create_mood(
    body: MoodEntryIn,
    db: DB,
    user: ConsentedUser,
):
    safety = evaluate_safety(body.reflection_note or "", mood_score=body.mood_score, country_code=user.country_code)
    row = MoodEntry(
        user_id=user.user_id,
        entry_date=body.entry_date,
        mood_score=body.mood_score,
        distress_score=body.distress_score,
        energy_level=body.energy_level,
        sleep_hours=body.sleep_hours,
        sleep_quality=body.sleep_quality,
        stress_level=body.stress_level,
        functioning_score=body.functioning_score,
        activities=body.activities,
        reflection_note=body.reflection_note,
    )
    db.add(row)
    db.add(
        ProgressRecord(
            user_id=user.user_id,
            period_date=body.entry_date,
            metric_name="mood_score",
            metric_value=float(body.mood_score),
            provenance="user_reported",
        )
    )
    await db.commit()
    return {
        "entry_id": str(row.entry_id),
        "entry_date": row.entry_date.isoformat(),
        "mood_score": row.mood_score,
        "alert": safety.alert,
    }


@router.get("/export")
async def export_my_data(user: CurrentUser, db: DB):
    moods = (await db.scalars(select(MoodEntry).where(MoodEntry.user_id == user.user_id))).all()
    assessments = (await db.scalars(select(AssessmentResult).where(AssessmentResult.user_id == user.user_id))).all()
    convs = (await db.scalars(select(Conversation).where(Conversation.user_id == user.user_id))).all()
    conv_ids = [c.conversation_id for c in convs]
    msgs = (
        await db.scalars(select(Message).where(Message.conversation_id.in_(conv_ids)).order_by(Message.position))
    ).all() if conv_ids else []
    summaries = (await db.scalars(select(ConversationSummary).where(ConversationSummary.user_id == user.user_id))).all()
    symptoms = (await db.scalars(select(ReportedSymptom).where(ReportedSymptom.user_id == user.user_id))).all()
    emotions = (await db.scalars(select(EmotionalObservation).where(EmotionalObservation.user_id == user.user_id))).all()
    triggers = (await db.scalars(select(Trigger).where(Trigger.user_id == user.user_id))).all()
    interventions = (await db.scalars(select(InterventionSession).where(InterventionSession.user_id == user.user_id))).all()
    feedback = (await db.scalars(select(ResourceFeedback).where(ResourceFeedback.user_id == user.user_id))).all()
    await record_audit(db, "privacy.export", actor_user_id=user.user_id, actor_role=user.role)
    await db.commit()
    return {
        "user": {"user_id": str(user.user_id), "display_name": user.display_name, "email": user.email},
        "mood_entries": [
            {
                "date": m.entry_date.isoformat(),
                "mood_score": m.mood_score,
                "distress_score": m.distress_score,
                "sleep_hours": m.sleep_hours,
                "stress_level": m.stress_level,
                "functioning_score": m.functioning_score,
                "activities": m.activities,
                "note": m.reflection_note,
            }
            for m in moods
        ],
        "assessment_results": [
            {
                "code": a.assessment_code,
                "answers": a.answers_json,
                "score": a.total_score,
                "severity": a.severity_label,
                "taken_at": a.taken_at.isoformat(),
            }
            for a in assessments
        ],
        "conversations": [
            {
                "conversation_id": str(c.conversation_id),
                "title": c.title,
                "message_count": c.message_count,
                "messages": [
                    {"sender": m.sender, "content": m.content, "provider": m.provider, "created_at": m.created_at.isoformat()}
                    for m in msgs
                    if m.conversation_id == c.conversation_id
                ],
            }
            for c in convs
        ],
        "session_summaries": [
            {"summary_text": s.summary_text, "main_concerns": s.main_concerns, "updated_at": s.updated_at.isoformat()}
            for s in summaries
        ],
        "reported_symptoms": [
            {"symptom_name": s.symptom_name, "category": s.category, "provenance": s.provenance, "notes": s.notes}
            for s in symptoms
        ],
        "emotional_observations": [
            {"emotion": e.emotion, "provenance": e.provenance, "evidence_excerpt": e.evidence_excerpt}
            for e in emotions
        ],
        "triggers": [
            {"label": t.label, "provenance": t.provenance, "user_confirmed": t.user_confirmed}
            for t in triggers
        ],
        "intervention_sessions": [
            {"intervention_id": i.intervention_id, "status": i.status, "notes": i.notes, "started_at": i.started_at.isoformat()}
            for i in interventions
        ],
        "resource_feedback": [
            {"resource_id": f.resource_id, "intervention_id": f.intervention_id, "helpfulness": f.helpfulness, "notes": f.notes}
            for f in feedback
        ],
    }


@router.delete("/account")
async def erase_my_account(user: CurrentUser, db: DB):
    uid = user.user_id
    await record_audit(db, "privacy.delete_account", actor_user_id=None, actor_role=user.role, target_type="user", target_id=str(uid))
    res = await db.execute(delete(User).where(User.user_id == uid))
    await db.commit()
    if not res.rowcount:
        raise HTTPException(status_code=404, detail="Account not found.")
    return {"erased": True}
