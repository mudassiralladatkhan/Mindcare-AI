"""Progress & Longitudinal Trend Service.

Fixes the v1 duplicate-date bug by grouping multiple mood entries on the same calendar date into one daily point.
Never claims causation between interventions and score changes.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import AssessmentResult, InterventionSession, MoodEntry


def _avg(values: List[float]) -> Optional[float]:
    return round(sum(values) / len(values), 1) if values else None


def compute_streak(dates: List[date], today: date) -> int:
    unique = {d for d in dates if d <= today + timedelta(days=1)}
    if not unique or max(unique) < today - timedelta(days=1):
        return 0
    cursor = max(unique)
    streak = 0
    while cursor in unique:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def group_mood_by_day(entries: List[MoodEntry]) -> List[Dict[str, Any]]:
    by_day: Dict[date, List[MoodEntry]] = defaultdict(list)
    for entry in entries:
        by_day[entry.entry_date].append(entry)

    result = []
    for day in sorted(by_day):
        rows = sorted(by_day[day], key=lambda r: r.created_at, reverse=True)
        moods = [float(r.mood_score) for r in rows]
        distress = [float(r.distress_score) for r in rows if r.distress_score is not None]
        stresses = [float(r.stress_level) for r in rows if r.stress_level is not None]
        func_vals = [float(r.functioning_score) for r in rows if r.functioning_score is not None]
        sleep = next((r.sleep_hours for r in rows if r.sleep_hours is not None), None)
        activities = sorted({a for r in rows for a in (r.activities or [])})
        result.append(
            {
                "date": day.isoformat(),
                "entries_count": len(rows),
                "mood_score": _avg(moods),
                "distress_score": _avg(distress),
                "stress_level": _avg(stresses),
                "functioning_score": _avg(func_vals),
                "sleep_hours": sleep,
                "activities": activities,
            }
        )
    return result


async def build_progress_overview(db: AsyncSession, user_id: uuid.UUID, today: Optional[date] = None) -> Dict[str, Any]:
    ref_today = today or date.today()
    entries = (
        await db.scalars(
            select(MoodEntry)
            .where(MoodEntry.user_id == user_id)
            .order_by(desc(MoodEntry.entry_date), desc(MoodEntry.created_at))
            .limit(180)
        )
    ).all()
    assessments = (
        await db.scalars(
            select(AssessmentResult)
            .where(AssessmentResult.user_id == user_id)
            .order_by(AssessmentResult.taken_at)
        )
    ).all()
    interventions = (
        await db.scalars(
            select(InterventionSession)
            .where(InterventionSession.user_id == user_id)
            .order_by(desc(InterventionSession.started_at))
            .limit(100)
        )
    ).all()

    daily = group_mood_by_day(entries)
    streak = compute_streak([e.entry_date for e in entries], ref_today)
    sleep_vals = [d["sleep_hours"] for d in daily[-30:] if d["sleep_hours"] is not None]

    by_assessment: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for res in assessments:
        by_assessment[res.assessment_code].append(
            {
                "result_id": str(res.result_id),
                "total_score": res.total_score,
                "severity_label": res.severity_label,
                "self_harm_flag": res.self_harm_flag,
                "taken_at": res.taken_at.isoformat(),
            }
        )

    completed_count = sum(1 for i in interventions if i.status == "completed")

    # Simple non-causal pattern note
    patterns: List[str] = []
    slept_well = [d["mood_score"] for d in daily if d["sleep_hours"] is not None and d["sleep_hours"] >= 7 and d["mood_score"] is not None]
    slept_less = [d["mood_score"] for d in daily if d["sleep_hours"] is not None and d["sleep_hours"] < 7 and d["mood_score"] is not None]
    if len(slept_well) >= 2 and len(slept_less) >= 2:
        patterns.append(
            f"On {len(slept_well)} days with 7+ hours of sleep, your mood averaged {_avg(slept_well)}/10 "
            f"vs {_avg(slept_less)}/10 on {len(slept_less)} shorter-sleep days. "
            "This is a pattern in your entries, not proof of causation."
        )

    return {
        "disclaimer": (
            "All mood, sleep, and questionnaire trends are self-reported. "
            "Changes over time do not prove that any single exercise caused improvement."
        ),
        "latest_mood": entries[0].mood_score if entries else None,
        "average_sleep_30d": _avg(sleep_vals),
        "streak_days": streak,
        "completed_interventions": completed_count,
        "total_interventions_logged": len(interventions),
        "daily_series": daily[-30:],
        "assessment_trends": dict(by_assessment),
        "patterns": patterns,
    }
