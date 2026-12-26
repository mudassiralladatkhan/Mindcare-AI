"""Assessment Service: PHQ-9, GAD-7, PSS-10, and Sleep & Wellbeing Check-In.

Respects reverse scoring (PSS-10 items 4, 5, 7, 8), licensing attributions, non-diagnostic disclaimers,
and immediate escalation on PHQ-9 item 9 > 0.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import Assessment

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def load_assessment_catalog() -> List[Dict[str, Any]]:
    data = json.loads((DATA_DIR / "assessments.json").read_text(encoding="utf-8"))
    return list(data.get("assessments", []))


def get_assessment_definition(code: str) -> Dict[str, Any]:
    target = code.upper().strip()
    for item in load_assessment_catalog():
        if item["code"].upper() == target:
            return item
    raise KeyError(f"Unknown assessment code: {code}")


async def seed_assessments(db: AsyncSession) -> None:
    for item in load_assessment_catalog():
        if await db.get(Assessment, item["code"]) is None:
            db.add(
                Assessment(
                    code=item["code"],
                    title=item["title"],
                    description=item["description"],
                    item_count=len(item["questions"]),
                    max_score=item["max_score"],
                    license_note=item["license_note"],
                    interpretation_note=item["interpretation_note"],
                )
            )
    await db.commit()


def score_assessment(code: str, answers: List[int]) -> Dict[str, Any]:
    defn = get_assessment_definition(code)
    expected = len(defn["questions"])
    if len(answers) != expected:
        raise ValueError(f"{defn['code']} expects exactly {expected} answers, got {len(answers)}.")
    min_v, max_v = min(defn["scale_values"]), max(defn["scale_values"])
    if any(not isinstance(a, int) or isinstance(a, bool) or a < min_v or a > max_v for a in answers):
        raise ValueError(f"Answers for {defn['code']} must be integers between {min_v} and {max_v}.")

    reverse_set = set(defn.get("reverse_indices", []))
    scored = [max_v - a if i in reverse_set else a for i, a in enumerate(answers)]
    total = sum(scored)
    severity = next(label for ceiling, label in defn["bands"] if total <= ceiling)

    sh_idx = defn.get("self_harm_index")
    self_harm_flag = bool(sh_idx is not None and answers[sh_idx] > 0)

    clinician_cutoff = defn.get("talk_to_clinician_from")
    suggest_clinician = clinician_cutoff is not None and total >= clinician_cutoff
    advice = (
        "Because this score is elevated, talking it over with a qualified doctor or counsellor is strongly recommended."
        if suggest_clinician
        else "If daily life feels harder than this number suggests, trust your experience and reach out for support."
    )
    return {
        "assessment_code": defn["code"],
        "title": defn["title"],
        "total_score": total,
        "max_score": defn["max_score"],
        "severity_label": severity,
        "self_harm_flag": self_harm_flag,
        "suggest_clinician": suggest_clinician,
        "interpretation": (
            f"You scored {total} out of {defn['max_score']} ({severity.lower()}). "
            f"{defn['interpretation_note']} {advice}"
        ),
    }
