"""Looks for simple patterns in a person's own mood entries and chats. It compares averages; it cannot show causes."""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional

from database import DailyMoodLog, Message

ENOUGH_SLEEP_HOURS = 7
DAYS_NEEDED = 2          # in each group, before a pattern is mentioned
CLEAR_DIFFERENCE = 0.5   # mood points; anything smaller is called "about the same"
CHAT_DAYS_SHOWN = 7

_EXERCISE = re.compile(
    r"\b(exercis(e|ed|es|ing)|work(ed|ing)? ?out|workouts?|gym|run|runs|running|ran|jog|jogged|jogging|walk|walks|walked|walking"
    r"|yoga|cycling|cycled|swim|swam|swimming|sports?|cricket|football|badminton|tennis|basketball|volleyball|hockey|kabaddi"
    r"|danc(e|ed|ing)|hik(e|ed|ing)|aerobics|zumba|stretching)\b", re.IGNORECASE)
_NOT_DONE = re.compile(r"\b(no|not|didn'?t|did not|skip(ped)?|miss(ed)?|without|instead of)\b", re.IGNORECASE)
_CAVEAT = "This is a pattern in your own entries, not proof that one causes the other."


def _average(values: List[float]) -> Optional[float]:
    return round(sum(values) / len(values), 1) if values else None


def is_exercise(activity: str) -> bool:
    return bool(_EXERCISE.search(activity)) and not _NOT_DONE.search(activity)


def _days(logs: Iterable[DailyMoodLog]) -> List[Dict[str, Any]]:
    """One row per calendar day, because two entries on the same day are not two days."""
    by_date: Dict[date, List[DailyMoodLog]] = {}
    for log in logs:
        by_date.setdefault(log.log_date, []).append(log)
    return [{
        "mood": sum(e.mood_score for e in entries) / len(entries),
        # Entries are newest first, so this is the last sleep figure given for the day. 0 hours is a real answer.
        "sleep": next((e.sleep_hours for e in entries if e.sleep_hours is not None), None),
        "exercise": any(is_exercise(a) for e in entries for a in e.activities or []),
    } for entries in by_date.values()]


def _compare(first: List[float], second: List[float], first_days: str, second_days: str) -> Optional[str]:
    """One sentence comparing two groups of days, or None when there are too few days to say anything."""
    if min(len(first), len(second)) < DAYS_NEEDED:
        return None
    a, b = _average(first), _average(second)
    figures = f"{a} out of 10 on {len(first)} {first_days}, and {b} on {len(second)} {second_days}"
    if abs(sum(first) / len(first) - sum(second) / len(second)) < CLEAR_DIFFERENCE:
        return f"Your mood was about the same either way: {figures}."
    return f"Your mood averaged {figures}. {_CAVEAT}"


def find_patterns(logs: List[DailyMoodLog]) -> Dict[str, Any]:
    """logs: newest first."""
    days = _days(logs)
    slept = [d["mood"] for d in days if d["sleep"] is not None and d["sleep"] >= ENOUGH_SLEEP_HOURS]
    slept_less = [d["mood"] for d in days if d["sleep"] is not None and d["sleep"] < ENOUGH_SLEEP_HOURS]
    active = [d["mood"] for d in days if d["exercise"]]
    not_active = [d["mood"] for d in days if not d["exercise"]]
    insights = [text for text in (
        _compare(slept, slept_less, f"days with {ENOUGH_SLEEP_HOURS} or more hours of sleep", "days with less sleep"),
        _compare(active, not_active, "days when you noted exercise", "days when you did not"),
    ) if text]
    return {
        "entry_count": len(logs),
        "sufficient_data": bool(insights),
        "insights": insights,
        "averages": {
            "mood_after_7h_sleep": _average(slept),
            "mood_after_less_sleep": _average(slept_less),
            "mood_with_exercise": _average(active),
            "mood_without_exercise": _average(not_active),
        },
    }


def chat_summary(messages: Iterable[Message], utc_offset: timedelta) -> Dict[str, Any]:
    """What the last seven days with chat messages looked like, by the person's own calendar. messages: newest first."""
    by_day: Dict[date, List[Message]] = {}
    for message in messages:
        day = (message.created_at + utc_offset).date()
        if day not in by_day and len(by_day) == CHAT_DAYS_SHOWN:
            break
        by_day.setdefault(day, []).append(message)

    daily = []
    for day in sorted(by_day):
        written = [m for m in by_day[day] if m.sender == "patient"]
        scores = [m.sentiment_score for m in written if m.sentiment_score is not None]
        daily.append({"date": day, "average": round(sum(scores) / len(scores), 2) if scores else None, "messages": len(written)})

    analyses = [(m.details or {}).get("analysis") or {} for day in by_day.values() for m in day if m.sender == "bot"]
    states = Counter(a["polyvagal_state"] for a in analyses if a.get("polyvagal_state") not in (None, "UNKNOWN"))
    dominant = None
    if states:
        state, count = states.most_common(1)[0]
        dominant = {"state": state, "percent": round(100 * count / states.total()), "messages": states.total()}
    return {"daily_sentiment": daily, "dominant_state": dominant}
