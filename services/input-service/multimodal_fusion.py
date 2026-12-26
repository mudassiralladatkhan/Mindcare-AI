"""Combines what the words, the voice and the mood check-in say into one rough estimate.

The calculation is deliberately simple, so that anyone can follow it by hand:

1. Every input that is really there gets a distress value from 0 (none) to 1 (very high).
       words: 0.75 x how negative they are, + 0.1 for each symptom (3 at most), + 0.2 for a warning sign
       voice: the stress index from voice_analyzer.py
       mood:  0 for a rating of 7 or more, rising evenly to 1 for a rating of 1
2. distress = the weighted average of those values. An input that is missing is left out and its weight is shared.
3. severity comes from distress, plus a few minimum levels. How sure the text model is never changes the severity:
   a model can be very sure about something mild.

The weights and limits are sensible choices made by hand. They were not learned from data or tested on patients.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

WEIGHTS = {"text": 0.5, "voice": 0.15, "mood": 0.35}  # voice counts least because it is the roughest guess
INPUT_NAMES = {"text": "your words", "voice": "the sound of your voice", "mood": "your mood rating"}
SEVERITIES = ("NONE", "MILD", "MODERATE", "SEVERE")

SURE_FROM = 0.6             # below this the text model counts as unsure and the mood check-in may decide the label
LIKELY_FROM = 0.5           # below this the label is more likely wrong than right, so nothing else is built on it
PROTECTED_LABELS = ("Bipolar", "Personality Disorder", "Suicidal")  # a mood rating never replaces these
DOUBT_WITHOUT_NUMBER = 0.7  # word matching and mood ratings cannot tell how sure they are, so we assume "not very"

# Words in the "primary concern" a person can pick: what to look for, the label it suggests, how to say it back.
CONCERNS = (
    (r"panic|anxi|worr", "Anxiety", "panic or worry"),
    (r"work|exam|stud|college|stress", "Stress", "stress"),
    (r"depress|fatigue|low mood|sad", "Depression", "feeling low and worn out"),
    (r"sleep|insomnia", None, "trouble sleeping"),
)


class MoodCheckin(BaseModel):
    mood_score: int = Field(ge=1, le=10)  # 1 is the worst, 10 is the best
    energy_level: Optional[Literal["LOW", "MEDIUM", "HIGH"]] = None
    primary_concern: Optional[str] = Field(None, max_length=100)

    @field_validator("energy_level", mode="before")
    @classmethod
    def _any_letter_case(cls, value: Any) -> Any:
        return (value.strip().upper() or None) if isinstance(value, str) else value


def find_concern(mood: Optional[MoodCheckin]) -> tuple[Optional[str], Optional[str]]:
    """(label, words to say it back) for the concern the person picked, or (None, None)."""
    text = (mood.primary_concern or "").lower() if mood else ""
    return next(((label, words) for pattern, label, words in CONCERNS if re.search(pattern, text)), (None, None))


def text_distress(condition: str, sentiment: Optional[float], symptoms: List[str], warning_signs: List[str]) -> Optional[float]:
    """0 to 1, or None when nothing could be read from the text."""
    if sentiment is not None:
        value = 0.75 * max(0.0, -sentiment)
    elif condition not in ("Unclear", "Normal"):
        value = 0.3  # we know the kind of problem but not how strong it is
    elif condition == "Normal" or symptoms or warning_signs:
        value = 0.0
    else:
        return None
    return min(1.0, value + 0.1 * min(3, len(symptoms)) + (0.2 if warning_signs else 0.0))


def mood_distress(score: int) -> float:
    return max(0.0, min(1.0, (7 - score) / 6))


def _label_from_mood(mood: MoodCheckin, distress: Optional[float], has_signs: bool, words_agree: bool) -> Optional[str]:
    concern, _ = find_concern(mood)
    if concern and mood.mood_score <= 6:
        return concern
    if mood.mood_score <= 3:
        return {"LOW": "Depression", "HIGH": "Anxiety"}.get(mood.energy_level or "")
    if mood.mood_score >= 8 and words_agree and not has_signs and (distress is None or distress < 0.2):
        return "Normal"
    return None


def _severity(distress: Optional[float], condition: str, mood: Optional[MoodCheckin], serious_sign: bool, has_signs: bool) -> str:
    # The limits are compared after rounding, so 0.75 x 0.6 counts as 0.45.
    value = round(distress or 0.0, 2)
    level = 3 if value >= 0.75 else 2 if value >= 0.45 else 1 if value >= 0.2 else 0
    if condition not in ("Normal", "Unclear") or has_signs:
        level = max(level, 1)
    if serious_sign:
        level = max(level, 2)
    if mood and mood.mood_score <= 3:
        level = max(level, 3 if mood.mood_score <= 2 else 2)
    return SEVERITIES[level]


def _body_state(hint: Optional[str], condition: str, confidence: Optional[float], voice: Dict[str, Any], severity: str) -> str:
    """The first real sign wins: the words, then the label, then the voice. Without any sign it stays UNKNOWN."""
    from_label = {"Anxiety": "SYMPATHETIC", "Stress": "SYMPATHETIC", "Depression": "DORSAL_VAGAL"}
    if severity == "NONE":
        from_label["Normal"] = "VENTRAL_VAGAL"
    label_state = from_label.get(condition) if confidence is None or confidence >= LIKELY_FROM else None
    from_voice = {"tense": "SYMPATHETIC", "flat": "DORSAL_VAGAL"}
    for state in (hint, label_state, from_voice.get(voice["description"])):
        # "Calm and connected" cannot be right for someone who is clearly having a hard time.
        if state and not (state == "VENTRAL_VAGAL" and severity in ("MODERATE", "SEVERE")):
            return state
    return "UNKNOWN"


def _join(items: List[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def fuse(*, condition: str, source: str, confidence: Optional[float], sentiment: Optional[float], symptoms: List[str],
         warning_signs: List[str], serious_sign: bool, language_hint: Optional[str], voice: Dict[str, Any],
         mood: Optional[MoodCheckin], has_text: bool) -> Dict[str, Any]:
    """Returns the estimate, with the Fusion part of the chat reply under "fusion"."""
    values = {
        "text": text_distress(condition, sentiment, symptoms, warning_signs) if has_text else None,
        "voice": voice["stress_index"],
        "mood": mood_distress(mood.mood_score) if mood else None,
    }
    used = [name for name in WEIGHTS if values[name] is not None]
    total = sum(WEIGHTS[name] for name in used)
    weights = {name: WEIGHTS[name] / total for name in used}
    distress = sum(weights[name] * values[name] for name in used) if used else None
    disagreement = max(values[n] for n in used) - min(values[n] for n in used) if len(used) > 1 else None

    text_only = {"condition": condition, "confidence": confidence, "distress": _round(values["text"])}
    unsure = condition == "Unclear" or (confidence is not None and confidence < SURE_FROM)
    if mood and unsure and condition not in PROTECTED_LABELS:
        label = _label_from_mood(mood, values["text"], bool(symptoms or warning_signs),
                                 # "I have been having mood swings" with a high mood is not simply a good day.
                                 words_agree=not has_text or (sentiment is not None and sentiment >= 0.2))
        if label and label != condition:
            # The old confidence belonged to the old label, so it is dropped with it.
            condition, source, confidence = label, "mood_checkin", None

    label_from_mood = source == "mood_checkin" and condition != "Unclear"

    severity = _severity(distress, condition, mood, serious_sign, bool(symptoms or warning_signs))

    # Uncertainty: how much the text model doubts its label, plus a little when the inputs disagree or when there is
    # only one input and nothing to compare it with.
    if condition == "Unclear":
        doubt = 1.0
    else:
        doubt = DOUBT_WITHOUT_NUMBER if confidence is None else 1 - confidence
    uncertainty = round(min(1.0, doubt + (0.1 if disagreement is None else 0.3 * disagreement)), 2)

    return {
        "condition": condition,
        "condition_source": source,
        "confidence": confidence,
        # Half of the disagreement is taken off, so that conflicting inputs lower the number people see.
        "calibrated_confidence": None if confidence is None else round(confidence * (1 - 0.5 * (disagreement or 0)), 3),
        "severity": severity,
        "polyvagal_state": _body_state(language_hint, condition, confidence, voice, severity),
        "uncertainty": uncertainty,
        "uncertainty_level": _level(uncertainty),
        "fusion": {
            "inputs_used": used,
            "inputs_missing": [name for name in WEIGHTS if name not in used],
            "weights": {name: round(weight, 3) for name, weight in weights.items()},
            "distress": _round(distress),
            "disagreement": _round(disagreement),
            "uncertainty": uncertainty,
            "uncertainty_level": _level(uncertainty),
            "comparison": {
                "text_only": text_only,
                "voice_only": {"description": voice["description"], "distress": voice["stress_index"]} if voice["available"] else None,
                "combined": {"condition": condition, "severity": severity, "distress": _round(distress)},
            },
            "explanation": _explain(used, disagreement, has_text, voice, mood, label_from_mood, serious_sign),
        },
    }


def _round(value: Optional[float]) -> Optional[float]:
    return None if value is None else round(value, 2)


def _level(uncertainty: float) -> str:
    return "LOW" if uncertainty < 0.35 else "MODERATE" if uncertainty < 0.6 else "HIGH"


def _explain(used: List[str], disagreement: Optional[float], has_text: bool, voice: Dict[str, Any],
             mood: Optional[MoodCheckin], label_from_mood: bool, serious_sign: bool) -> str:
    lines = []
    if used:
        lines.append(f"This estimate uses {_join([INPUT_NAMES[name] for name in used])}.")
    else:
        lines.append("There was nothing to base an estimate on this time.")
    if has_text and used and "text" not in used:
        lines.append("Your words could not be rated this time.")
    if voice["description"] == "flat":
        lines.append("Your voice sounded flat, which says nothing clear about stress, so it was not counted.")
    if disagreement is not None:
        if disagreement < 0.25:
            lines.append("They point in a similar direction.")
        elif disagreement < 0.5:
            lines.append("They differ somewhat.")
        else:
            lines.append("They point in different directions, so please read this with extra care.")
    if label_from_mood:
        lines.append("The label comes from your mood check-in" + (", because the words alone were not clear enough." if has_text else "."))
    if mood and mood.mood_score <= 3:
        lines.append(f"A mood rating of {mood.mood_score} always counts as at least {'severe' if mood.mood_score <= 2 else 'moderate'}.")
    if serious_sign:
        lines.append("Something you mentioned can affect your health, so the level is at least moderate.")
    if used:
        lines.append("This is an automatic estimate and it can be wrong.")
    return " ".join(lines)
