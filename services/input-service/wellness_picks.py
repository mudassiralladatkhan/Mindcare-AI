"""The exercise library, and how one exercise is chosen for a person."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

LIBRARY: Dict[str, Any] = json.loads(
    (Path(__file__).resolve().parent.parent / "shared" / "wellness_library.json").read_text(encoding="utf-8"))
EXERCISES: Dict[str, Dict[str, Any]] = {e["id"]: e for e in LIBRARY["exercises"]}

_POINTS = {"VERY_HELPFUL": 2, "SOMEWHAT_HELPFUL": 1, "NEUTRAL": 0, "NOT_HELPFUL": -1}
_NEEDS = {
    "ACUTE_PANIC": "moments of panic",
    "LOW_ENERGY": "low energy",
    "WORK_STRESS": "work or study stress",
    "RACING_THOUGHTS_SLEEP": "racing thoughts at bedtime",
    "QUICK_RESET": "a quick reset",
}
_KINDS = {"BREATHWORK": "breathing", "SOMATIC": "body-based", "JOURNALING": "writing"}


def _minutes(number: int) -> str:
    return f"{number} minute" if number == 1 else f"{number} minutes"


def recommend(need: str, minutes: int, category: Optional[str], ratings: Mapping[str, str]) -> Dict[str, Any]:
    """ratings: this person's latest rating for each exercise id they have rated."""
    liked_kinds: Dict[str, int] = {}
    for exercise_id, rating in ratings.items():
        if exercise_id in EXERCISES:
            kind = EXERCISES[exercise_id]["category"]
            liked_kinds[kind] = liked_kinds.get(kind, 0) + _POINTS[rating]

    fits = [e for e in EXERCISES.values() if e["duration_mins"] <= minutes]
    shortest = min(e["duration_mins"] for e in EXERCISES.values())
    choices = fits or [e for e in EXERCISES.values() if e["duration_mins"] == shortest]

    def order(e: Dict[str, Any]) -> tuple:  # the smallest wins; on a tie, the first in the library
        return (
            ratings.get(e["id"]) == "NOT_HELPFUL",
            e["target_need"] != need,
            e["target_need"] != "QUICK_RESET",  # when nothing suits the need, a general exercise is the safest second choice
            category is not None and e["category"] != category,
            -_POINTS.get(ratings.get(e["id"], "NEUTRAL"), 0),
            -liked_kinds.get(e["category"], 0),
        )

    picked = min(choices, key=order)
    return {"recommended_activity": picked,
            "reason": _reason(picked, need, minutes, category, ratings, bool(fits), liked_kinds)}


def _reason(e: Dict[str, Any], need: str, minutes: int, category: Optional[str], ratings: Mapping[str, str],
            anything_fits: bool, liked_kinds: Mapping[str, int]) -> str:
    kind = _KINDS[e["category"]]
    length = _minutes(e["duration_mins"])
    parts = []
    if e["target_need"] == need:
        parts.append(f"This one is meant for {_NEEDS[need]}.")
    else:
        parts.append(f"We did not find a good match for {_NEEDS[need]} this time, so here is one for {_NEEDS[e['target_need']]} instead.")
    if anything_fits:
        parts.append(f"It takes about {length}, which fits the time you have.")
    else:
        parts.append(f"Nothing here is as short as {_minutes(minutes)}. This is one of the shortest, at about {length}.")
    if category and e["category"] != category:
        parts.append(f"It is a {kind} exercise, because no {_KINDS[category]} exercise was a better fit for what you asked.")

    rating = ratings.get(e["id"])
    if rating == "NOT_HELPFUL":
        parts.append("You said before that it did not help, but nothing else fits. It is fine to skip it.")
    elif rating in ("VERY_HELPFUL", "SOMEWHAT_HELPFUL"):
        parts.append("You said before that it helped.")
    elif not category and liked_kinds.get(e["category"], 0) > 0:
        parts.append(f"You have found {kind} exercises helpful before.")
    return " ".join(parts)
