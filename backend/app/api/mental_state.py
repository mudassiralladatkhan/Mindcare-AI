"""Level 3 Mental-State Profile API — users can view, confirm/correct, and delete stored items."""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, DB
from app.models.entities import EmotionalObservation, ReportedSymptom, Trigger
from app.services.mental_state_service import build_longitudinal_profile

router = APIRouter(prefix="/api/v2/profile", tags=["mental-state"])


class TriggerUpdateIn(BaseModel):
    label: Optional[str] = Field(None, min_length=1, max_length=80)
    user_confirmed: Optional[bool] = None


class SymptomIn(BaseModel):
    symptom_name: str = Field(min_length=1, max_length=80)
    category: str = Field("physical", pattern="^(physical|sleep|energy|cognitive)$")
    intensity: Optional[int] = Field(None, ge=1, le=10)
    notes: Optional[str] = Field(None, max_length=1000)


@router.get("")
async def get_profile(user: CurrentUser, db: DB):
    return await build_longitudinal_profile(db, user.user_id)


@router.post("/symptoms", status_code=201)
async def add_symptom(body: SymptomIn, user: CurrentUser, db: DB):
    row = ReportedSymptom(
        user_id=user.user_id,
        symptom_name=body.symptom_name.strip().lower().replace(" ", "_"),
        category=body.category,
        intensity=body.intensity,
        provenance="user_reported",
        notes=body.notes,
        confidence=1.0,
    )
    db.add(row)
    await db.commit()
    return {"symptom_id": str(row.symptom_id), "symptom_name": row.symptom_name, "provenance": row.provenance}


@router.delete("/symptoms/{symptom_id}")
async def delete_symptom(symptom_id: uuid.UUID, user: CurrentUser, db: DB):
    row = await db.get(ReportedSymptom, symptom_id)
    if row is None or row.user_id != user.user_id:
        raise HTTPException(status_code=404, detail="Symptom record not found.")
    await db.delete(row)
    await db.commit()
    return {"deleted": True}


@router.patch("/triggers/{trigger_id}")
async def update_trigger(trigger_id: uuid.UUID, body: TriggerUpdateIn, user: CurrentUser, db: DB):
    row = await db.get(Trigger, trigger_id)
    if row is None or row.user_id != user.user_id:
        raise HTTPException(status_code=404, detail="Trigger not found.")
    if body.label is not None:
        row.label = body.label.strip().lower().replace(" ", "_")
        row.provenance = "user_reported"
    if body.user_confirmed is not None:
        row.user_confirmed = body.user_confirmed
        if body.user_confirmed:
            row.provenance = "user_reported"
    await db.commit()
    return {"trigger_id": str(row.trigger_id), "label": row.label, "user_confirmed": row.user_confirmed, "provenance": row.provenance}


@router.delete("/triggers/{trigger_id}")
async def delete_trigger(trigger_id: uuid.UUID, user: CurrentUser, db: DB):
    row = await db.get(Trigger, trigger_id)
    if row is None or row.user_id != user.user_id:
        raise HTTPException(status_code=404, detail="Trigger not found.")
    await db.delete(row)
    await db.commit()
    return {"deleted": True}


@router.delete("/emotions/{observation_id}")
async def delete_emotion(observation_id: uuid.UUID, user: CurrentUser, db: DB):
    row = await db.get(EmotionalObservation, observation_id)
    if row is None or row.user_id != user.user_id:
        raise HTTPException(status_code=404, detail="Observation not found.")
    await db.delete(row)
    await db.commit()
    return {"deleted": True}
