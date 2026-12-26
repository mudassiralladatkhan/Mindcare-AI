"""Clinical Assessments API (PHQ-9, GAD-7, PSS-10, Sleep & Wellbeing)."""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from app.api.deps import ConsentedUser, CurrentUser, DB
from app.models.entities import AssessmentResult, CrisisEvent
from app.services.assessment_service import (
    get_assessment_definition,
    load_assessment_catalog,
    score_assessment,
)
from app.services.crisis_service import evaluate_safety

router = APIRouter(prefix="/api/v2/assessments", tags=["assessments"])


class AssessmentSubmitIn(BaseModel):
    answers: List[int] = Field(min_length=1, max_length=30)


@router.get("")
async def catalog():
    return {"assessments": load_assessment_catalog()}


@router.get("/history")
async def history(user: CurrentUser, db: DB):
    rows = (
        await db.scalars(
            select(AssessmentResult)
            .where(AssessmentResult.user_id == user.user_id)
            .order_by(desc(AssessmentResult.taken_at))
            .limit(100)
        )
    ).all()
    return {
        "results": [
            {
                "result_id": str(r.result_id),
                "assessment_code": r.assessment_code,
                "total_score": r.total_score,
                "severity_label": r.severity_label,
                "self_harm_flag": r.self_harm_flag,
                "taken_at": r.taken_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.post("/{code}/submit", status_code=201)
async def submit_assessment(
    code: str,
    body: AssessmentSubmitIn,
    db: DB,
    user: ConsentedUser,
):
    try:
        get_assessment_definition(code)
        result = score_assessment(code, body.answers)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown assessment code.") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    row = AssessmentResult(
        user_id=user.user_id,
        assessment_code=result["assessment_code"],
        answers_json=body.answers,
        total_score=result["total_score"],
        severity_label=result["severity_label"],
        self_harm_flag=result["self_harm_flag"],
    )
    db.add(row)

    alert = None
    if result["self_harm_flag"]:
        safety = evaluate_safety(
            "Thoughts of hurting myself on PHQ-9 question 9", country_code=user.country_code
        )
        alert = safety.alert
        # Log it at the same level the safety engine itself assigns to this exact wording
        # (CRITICAL), instead of a hardcoded "HIGH" that would understate it for clinician review.
        db.add(
            CrisisEvent(
                user_id=user.user_id,
                source="assessment",
                category="SELF",
                level=safety.level if safety.level in ("CRITICAL", "HIGH") else "HIGH",
                trigger_type="PHQ9_Q9",
                trigger_text=f"PHQ-9 question 9 answered {body.answers[8]} out of 3",
            )
        )

    await db.commit()
    return {**result, "result_id": str(row.result_id), "taken_at": row.taken_at.isoformat(), "alert": alert}
