"""Checks everything a person writes for signs of danger, and builds the answer that is sent when nothing else works.

The rules themselves live in services/shared/crisis_rules.py. This file only decides what to run them on.
"""
from __future__ import annotations

from dataclasses import replace
from functools import reduce
from typing import Any, Dict, Optional

from crisis_rules import CrisisResult, check_text, possible_risk
from voice_analyzer import analyze_voice

# Most urgent first, the same order the shared rules use inside one text.
_LEVELS = ["CRITICAL", "HIGH", "CHECK_IN", "SAFE"]
_CATEGORIES = ["OVERDOSE", "SELF", "MEDICAL", "THIRD_PARTY"]
LOWEST_MOOD = 1


def _urgency(result: CrisisResult) -> tuple:
    category = _CATEGORIES.index(result.category) if result.category in _CATEGORIES else len(_CATEGORIES)
    return _LEVELS.index(result.level), category


def worse_of(a: CrisisResult, b: CrisisResult) -> CrisisResult:
    """The more urgent of two results, without losing a second concern the other one found."""
    worst, other = (a, b) if _urgency(a) <= _urgency(b) else (b, a)
    other_person = other.also_third_party or (other.detected and other.category == "THIRD_PARTY")
    return replace(
        worst,
        medical_caution=a.medical_caution or b.medical_caution,
        also_third_party=worst.also_third_party or (worst.detected and worst.category != "THIRD_PARTY" and other_person),
    )


def check_writing(*texts: Optional[str], mood_score: Optional[int] = None) -> CrisisResult:
    """Check each text on its own and return the worst result. The lowest mood score is a reason to ask, too."""
    result = reduce(worse_of, (check_text(t) for t in texts if t), CrisisResult())
    if mood_score == LOWEST_MOOD and not result.detected:
        return replace(possible_risk("MOOD"), medical_caution=result.medical_caution)
    return result


def check_raw_body(body: Any) -> CrisisResult:
    """Check a request that could not be read properly, so that a badly formed field never hides a cry for help."""
    if not isinstance(body, dict):
        return CrisisResult()
    voice = body["voice_input"] if isinstance(body.get("voice_input"), dict) else {}
    mood = body["self_reported_mood"] if isinstance(body.get("self_reported_mood"), dict) else {}
    texts = [body.get(k) for k in ("message", "reflection_note", "title", "text", "feedback_notes")]
    texts += [voice.get("transcript"), mood.get("primary_concern")]
    score = body.get("mood_score", mood.get("mood_score"))
    return check_writing(*(t for t in texts if isinstance(t, str)), mood_score=score)


def not_saved_note(reason: str) -> str:
    return f"What you wrote was not saved. {reason}"


def alert_only_reply(alert: Dict[str, Any], reason: str) -> Dict[str, Any]:
    """A complete chat answer that needs no sign-in, no consent, no database and no other service."""
    return {
        "bot_response": alert["message"],
        "stage_number": 0,  # outside the three numbered stages, like every alert of the pipeline
        "stage_label": "Safety first",
        "crisis_flag": alert["level"] in ("CRITICAL", "HIGH"),
        "alert": alert,
        "note": not_saved_note(reason),
        "analysis": None,
        "voice_analysis": analyze_voice(None),
        "multimodal_fusion": None,
        "treatment_plan": {"framework": "Safety first", "intervention_type": "SAFETY", "exercise": None, "recommended_video": None},
        "pipeline_trace": {},
    }
