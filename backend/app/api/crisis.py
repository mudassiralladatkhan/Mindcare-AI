"""Independent Crisis Safety & Helpline API (works even without login or DB)."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.crisis_service import evaluate_safety, load_helplines

router = APIRouter(prefix="/api/v2/crisis", tags=["crisis"])


class CrisisCheckIn(BaseModel):
    text: str = Field("", max_length=5000)
    mood_score: int | None = Field(None, ge=1, le=10)


@router.get("/helplines")
async def get_helplines():
    return {
        "disclaimer": (
            "Crisis screening uses automated heuristics and cannot guarantee safety. "
            "In immediate danger in India, call 112."
        ),
        "helplines": load_helplines(),
    }


@router.post("/check")
async def check_crisis(body: CrisisCheckIn):
    ev = evaluate_safety(body.text, mood_score=body.mood_score)
    return {
        "level": ev.level,
        "detected": ev.detected,
        "category": ev.category,
        "kind": ev.kind,
        "sensitive_topic": ev.sensitive_topic,
        "alert": ev.alert,
        "helplines": ev.helplines,
    }
