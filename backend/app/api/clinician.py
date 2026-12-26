"""Clinician Dashboard API with RBAC, assignment scoping, consent gating, care plans, and audit trails."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from app.api.deps import DB, latest_consent, require_roles
from app.core.audit import record_audit
from app.models.entities import (
    AssessmentResult,
    AuditLog,
    CarePlan,
    ClinicianAssignment,
    Conversation,
    ConversationSummary,
    CrisisEvent,
    Message,
    User,
    utcnow,
)
from app.services.progress_service import build_progress_overview

router = APIRouter(prefix="/api/v2/clinician", tags=["clinician"])
ClinicianUser = Annotated[User, Depends(require_roles("clinician", "admin"))]


class AssignIn(BaseModel):
    patient_id: uuid.UUID
    clinician_id: Optional[uuid.UUID] = None


class CarePlanIn(BaseModel):
    patient_id: uuid.UUID
    title: str = Field(min_length=1, max_length=160)
    goals: List[str] = Field(default_factory=list, max_length=20)
    clinician_notes: Optional[str] = Field(None, max_length=4000)
    follow_up_date: Optional[date] = None
    status: str = Field("draft", pattern="^(draft|approved|archived)$")


async def _ensure_assigned(db, clinician: User, patient_id: uuid.UUID) -> None:
    if clinician.role == "admin":
        return
    assigned = await db.scalar(
        select(ClinicianAssignment).where(
            ClinicianAssignment.clinician_id == clinician.user_id,
            ClinicianAssignment.patient_id == patient_id,
            ClinicianAssignment.status == "active",
        )
    )
    if assigned is None:
        raise HTTPException(status_code=403, detail="You are not assigned to this patient.")


@router.get("/patients")
async def list_assigned_patients(clinician: ClinicianUser, db: DB):
    if clinician.role == "admin":
        patients = (await db.scalars(select(User).where(User.role == "patient"))).all()
    else:
        ids = (
            await db.scalars(
                select(ClinicianAssignment.patient_id).where(
                    ClinicianAssignment.clinician_id == clinician.user_id,
                    ClinicianAssignment.status == "active",
                )
            )
        ).all()
        patients = (await db.scalars(select(User).where(User.user_id.in_(ids)))).all() if ids else []

    rows = []
    for p in patients:
        consent = await latest_consent(db, p.user_id)
        if not (consent and consent.clinician_share_consent):
            continue  # honor explicit consent gating
        open_alerts = (
            await db.scalars(
                select(CrisisEvent).where(
                    CrisisEvent.user_id == p.user_id,
                    CrisisEvent.acknowledged_at.is_(None),
                )
            )
        ).all()
        latest_phq = await db.scalar(
            select(AssessmentResult)
            .where(AssessmentResult.user_id == p.user_id, AssessmentResult.assessment_code == "PHQ-9")
            .order_by(desc(AssessmentResult.taken_at))
            .limit(1)
        )
        rows.append(
            {
                "patient_id": str(p.user_id),
                "label": f"Patient {p.user_id.hex[:6].upper()}",
                "open_alerts": len(open_alerts),
                "highest_alert": max((a.level for a in open_alerts), default="NONE"),
                "latest_phq9": latest_phq
                and {"score": latest_phq.total_score, "severity": latest_phq.severity_label, "taken_at": latest_phq.taken_at.isoformat()},
                "transcript_review_consented": bool(consent.transcript_review_consent),
                "last_active": p.last_active.isoformat(),
            }
        )
    await record_audit(db, "clinician.list_patients", actor_user_id=clinician.user_id, actor_role=clinician.role)
    await db.commit()
    return {"patients": rows}


@router.get("/patients/{patient_id}/overview")
async def patient_overview(patient_id: uuid.UUID, clinician: ClinicianUser, db: DB):
    await _ensure_assigned(db, clinician, patient_id)
    consent = await latest_consent(db, patient_id)
    if not (consent and consent.clinician_share_consent):
        raise HTTPException(status_code=403, detail="This user has not consented to clinician sharing.")

    progress = await build_progress_overview(db, patient_id)
    summaries = (
        await db.scalars(
            select(ConversationSummary)
            .where(ConversationSummary.user_id == patient_id)
            .order_by(desc(ConversationSummary.updated_at))
            .limit(5)
        )
    ).all()
    plans = (
        await db.scalars(
            select(CarePlan).where(CarePlan.patient_id == patient_id).order_by(desc(CarePlan.updated_at))
        )
    ).all()
    await record_audit(
        db,
        "clinician.view_patient_overview",
        actor_user_id=clinician.user_id,
        actor_role=clinician.role,
        target_type="user",
        target_id=str(patient_id),
    )
    await db.commit()
    return {
        "patient_id": str(patient_id),
        "label": f"Patient {patient_id.hex[:6].upper()}",
        "transcript_review_consented": bool(consent.transcript_review_consent),
        "progress": progress,
        "summaries": [
            {"summary_text": s.summary_text, "main_concerns": s.main_concerns, "updated_at": s.updated_at.isoformat()}
            for s in summaries
        ],
        "care_plans": [
            {
                "plan_id": str(cp.plan_id),
                "title": cp.title,
                "goals": cp.goals_json,
                "clinician_notes": cp.clinician_notes,
                "follow_up_date": cp.follow_up_date.isoformat() if cp.follow_up_date else None,
                "status": cp.status,
                "approved_at": cp.approved_at.isoformat() if cp.approved_at else None,
            }
            for cp in plans
        ],
    }


@router.get("/patients/{patient_id}/flagged-conversations")
async def flagged_conversations(patient_id: uuid.UUID, clinician: ClinicianUser, db: DB):
    await _ensure_assigned(db, clinician, patient_id)
    consent = await latest_consent(db, patient_id)
    if not (consent and consent.clinician_share_consent and consent.transcript_review_consent):
        raise HTTPException(status_code=403, detail="User has not consented to conversation transcript review.")

    convs = (
        await db.scalars(
            select(Conversation).where(Conversation.user_id == patient_id, Conversation.crisis_flagged.is_(True))
        )
    ).all()
    result = []
    for c in convs:
        msgs = (
            await db.scalars(select(Message).where(Message.conversation_id == c.conversation_id).order_by(Message.position))
        ).all()
        result.append(
            {
                "conversation_id": str(c.conversation_id),
                "title": c.title,
                "messages": [{"sender": m.sender, "content": m.content, "created_at": m.created_at.isoformat()} for m in msgs],
            }
        )
    await record_audit(
        db,
        "clinician.view_flagged_transcripts",
        actor_user_id=clinician.user_id,
        actor_role=clinician.role,
        target_type="user",
        target_id=str(patient_id),
    )
    await db.commit()
    return {"conversations": result}


@router.get("/alerts")
async def list_alerts(clinician: ClinicianUser, db: DB, open_only: bool = False):
    stmt = select(CrisisEvent).order_by(desc(CrisisEvent.created_at)).limit(100)
    if open_only:
        stmt = stmt.where(CrisisEvent.acknowledged_at.is_(None))
    events = (await db.scalars(stmt)).all()
    visible = []
    for ev in events:
        if ev.user_id is None:
            continue
        if clinician.role != "admin":
            assigned = await db.scalar(
                select(ClinicianAssignment).where(
                    ClinicianAssignment.clinician_id == clinician.user_id,
                    ClinicianAssignment.patient_id == ev.user_id,
                    ClinicianAssignment.status == "active",
                )
            )
            if assigned is None:
                continue
        visible.append(
            {
                "event_id": str(ev.event_id),
                "patient_id": str(ev.user_id),
                "label": f"Patient {ev.user_id.hex[:6].upper()}",
                "source": ev.source,
                "category": ev.category,
                "level": ev.level,
                "trigger_text": ev.trigger_text,
                "created_at": ev.created_at.isoformat(),
                "acknowledged_at": ev.acknowledged_at.isoformat() if ev.acknowledged_at else None,
            }
        )
    return {"alerts": visible}


@router.post("/alerts/{event_id}/acknowledge")
async def acknowledge_alert(event_id: uuid.UUID, clinician: ClinicianUser, db: DB):
    ev = await db.get(CrisisEvent, event_id)
    if ev is None:
        raise HTTPException(status_code=404, detail="Alert not found.")
    if ev.user_id:
        await _ensure_assigned(db, clinician, ev.user_id)
    ev.acknowledged_by = clinician.user_id
    ev.acknowledged_at = utcnow()
    await record_audit(
        db,
        "clinician.acknowledge_alert",
        actor_user_id=clinician.user_id,
        actor_role=clinician.role,
        target_type="crisis_event",
        target_id=str(event_id),
    )
    await db.commit()
    return {"acknowledged": True, "acknowledged_at": ev.acknowledged_at.isoformat()}


@router.post("/care-plans", status_code=201)
async def create_care_plan(body: CarePlanIn, clinician: ClinicianUser, db: DB):
    await _ensure_assigned(db, clinician, body.patient_id)
    cp = CarePlan(
        patient_id=body.patient_id,
        clinician_id=clinician.user_id,
        title=body.title.strip(),
        goals_json=body.goals,
        clinician_notes=body.clinician_notes,
        follow_up_date=body.follow_up_date,
        status=body.status,
        approved_at=utcnow() if body.status == "approved" else None,
    )
    db.add(cp)
    await record_audit(
        db,
        "clinician.create_care_plan",
        actor_user_id=clinician.user_id,
        actor_role=clinician.role,
        target_type="care_plan",
        target_id=str(cp.plan_id),
    )
    await db.commit()
    return {"plan_id": str(cp.plan_id), "status": cp.status}


@router.post("/assignments", status_code=201)
async def assign_patient(body: AssignIn, clinician: ClinicianUser, db: DB):
    if clinician.role != "admin" and body.clinician_id not in (None, clinician.user_id):
        raise HTTPException(status_code=403, detail="Only admins can assign patients to other clinicians.")
    patient = await db.get(User, body.patient_id)
    if patient is None or patient.role != "patient":
        raise HTTPException(status_code=404, detail="Patient not found.")
    consent = await latest_consent(db, body.patient_id)
    if not (consent and consent.clinician_share_consent):
        raise HTTPException(
            status_code=403,
            detail="This patient has not consented to being seen by a clinician.",
        )
    target_clinician = body.clinician_id or clinician.user_id
    existing = await db.scalar(
        select(ClinicianAssignment).where(
            ClinicianAssignment.clinician_id == target_clinician,
            ClinicianAssignment.patient_id == body.patient_id,
        )
    )
    if existing:
        existing.status = "active"
        await db.commit()
        return {"assignment_id": str(existing.assignment_id), "status": "active"}
    row = ClinicianAssignment(clinician_id=target_clinician, patient_id=body.patient_id, status="active")
    db.add(row)
    await record_audit(
        db,
        "clinician.assign_patient",
        actor_user_id=clinician.user_id,
        actor_role=clinician.role,
        target_type="user",
        target_id=str(body.patient_id),
    )
    await db.commit()
    return {"assignment_id": str(row.assignment_id), "status": "active"}


@router.get("/audit-logs")
async def audit_logs(clinician: ClinicianUser, db: DB):
    if clinician.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required for audit logs.")
    rows = (await db.scalars(select(AuditLog).order_by(desc(AuditLog.created_at)).limit(100))).all()
    return {
        "logs": [
            {
                "log_id": str(r.log_id),
                "actor_role": r.actor_role,
                "action": r.action,
                "target_type": r.target_type,
                "target_id": r.target_id,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }
