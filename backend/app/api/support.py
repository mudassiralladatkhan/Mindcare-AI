"""Support Recommendations, Reviewed RAG Library, Interventions, Feedback & Recovery Stories."""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import CurrentUser, DB
from app.models.entities import Intervention, InterventionSession, ResourceFeedback, SupportResource, utcnow
from app.services.crisis_service import evaluate_safety
from app.services.mental_state_service import analyze_message
from app.services.rag_service import retrieve_resources
from app.services.recommendation_service import recommend_support

router = APIRouter(prefix="/api/v2/support", tags=["support"])


class RecommendIn(BaseModel):
    context_text: str = Field(..., min_length=1, max_length=2000)


class StartInterventionIn(BaseModel):
    intervention_id: str
    conversation_id: Optional[uuid.UUID] = None
    status: str = Field("accepted", pattern="^(offered|accepted|rejected|completed|stopped)$")
    distress_before: Optional[int] = Field(None, ge=1, le=10)
    distress_after: Optional[int] = Field(None, ge=1, le=10)
    notes: Optional[str] = Field(None, max_length=3000)


class FeedbackIn(BaseModel):
    resource_id: Optional[str] = None
    intervention_id: Optional[str] = None
    helpfulness: str = Field(..., pattern="^(VERY_HELPFUL|SOMEWHAT_HELPFUL|NEUTRAL|NOT_HELPFUL|NOT_NOW)$")
    notes: Optional[str] = Field(None, max_length=2000)


@router.get("/interventions")
async def list_interventions(db: DB, category: Optional[str] = None):
    stmt = select(Intervention)
    if category:
        stmt = stmt.where(Intervention.category == category.upper())
    rows = (await db.scalars(stmt)).all()
    return {
        "interventions": [
            {
                "intervention_id": r.intervention_id,
                "title": r.title,
                "category": r.category,
                "duration_mins": r.duration_mins,
                "target_needs": r.target_needs,
                "description": r.description,
                "steps": r.steps_json,
                "rationale": r.rationale,
                "caution": r.caution,
                "evidence_status": r.evidence_status,
                "breathing": r.breathing_json,
            }
            for r in rows
        ]
    }


@router.get("/resources")
async def list_resources(
    db: DB,
    q: str = Query("", max_length=300),
    resource_type: Optional[str] = None,
    topic: Optional[str] = None,
):
    if q.strip():
        items = await retrieve_resources(db, q, resource_type=resource_type, limit=12)
    else:
        stmt = select(SupportResource).where(SupportResource.review_status == "approved")
        if resource_type:
            stmt = stmt.where(SupportResource.resource_type == resource_type)
        if topic:
            stmt = stmt.where(SupportResource.topic == topic)
        rows = (await db.scalars(stmt)).all()
        items = [
            {
                "resource_id": d.resource_id,
                "resource_type": d.resource_type,
                "topic": d.topic,
                "title": d.title,
                "summary": d.summary,
                "body_text": d.body_text,
                "url": d.url,
                "source_org": d.source_org,
                "review_date": d.review_date,
                "evidence_status": d.evidence_status,
                "limitations": d.limitations,
                "tags": d.tags,
            }
            for d in rows
        ]
    return {"resources": items}


@router.get("/recovery-stories")
async def list_recovery_stories(db: DB):
    rows = (
        await db.scalars(
            select(SupportResource).where(
                SupportResource.resource_type == "recovery_story",
                SupportResource.review_status == "approved",
                SupportResource.is_authentic_verified.is_(True),
            )
        )
    ).all()
    return {
        "policy": (
            "MindCare AI does not fabricate testimonials or recovery claims. "
            "Only consent-verified, reviewed real stories appear here."
        ),
        "stories": [
            {
                "resource_id": d.resource_id,
                "title": d.title,
                "summary": d.summary,
                "body_text": d.body_text,
                "source_org": d.source_org,
                "review_date": d.review_date,
                "limitations": d.limitations,
            }
            for d in rows
        ],
    }


@router.post("/recommend")
async def get_recommendation(body: RecommendIn, user: CurrentUser, db: DB):
    # analyze_message() alone never runs the real crisis/safety rules — its safety_level
    # defaults to "SAFE" unless a caller passes one in. Without this, a message like "I want to
    # end my life" sent here would just get an ordinary exercise suggestion instead of the
    # safety-first response every other part of the app gives for the same words.
    safety = evaluate_safety(body.context_text, country_code=user.country_code)
    analysis = analyze_message(body.context_text, safety_level=safety.level)
    return await recommend_support(
        db,
        user_id=user.user_id,
        message_text=body.context_text,
        analysis=analysis,
        safety_level=safety.level,
    )


@router.post("/interventions/sessions", status_code=201)
async def log_intervention_session(body: StartInterventionIn, user: CurrentUser, db: DB):
    if await db.get(Intervention, body.intervention_id) is None:
        raise HTTPException(status_code=404, detail="Intervention not found.")
    row = InterventionSession(
        user_id=user.user_id,
        intervention_id=body.intervention_id,
        conversation_id=body.conversation_id,
        status=body.status,
        distress_before=body.distress_before,
        distress_after=body.distress_after,
        notes=body.notes,
        completed_at=utcnow() if body.status == "completed" else None,
    )
    db.add(row)
    await db.commit()
    return {"session_id": str(row.session_id), "status": row.status}


@router.post("/feedback", status_code=201)
async def submit_feedback(body: FeedbackIn, user: CurrentUser, db: DB):
    if not body.resource_id and not body.intervention_id:
        raise HTTPException(status_code=422, detail="Provide either resource_id or intervention_id.")
    row = ResourceFeedback(
        user_id=user.user_id,
        resource_id=body.resource_id,
        intervention_id=body.intervention_id,
        helpfulness=body.helpfulness,
        notes=body.notes,
    )
    db.add(row)
    await db.commit()
    return {"feedback_id": str(row.feedback_id), "helpfulness": row.helpfulness}
