"""Describes how a voice message sounded, using only numbers the page really measured.

This is a rough guess about the sound, nothing more. How people speak differs a lot from person to person, so it
never names a condition. A number that was not measured stays unknown and is never replaced by a typical value.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field, field_validator

ROUGH_GUESS = "This is a rough guess from the sound alone, not a reading of how you feel."


class VoiceInput(BaseModel):
    transcript: Optional[str] = Field(None, max_length=5000)
    pitch_mean_hz: Optional[float] = None
    pitch_variability: Optional[float] = None  # how much the pitch moves (standard deviation in Hz)
    speaking_rate_wpm: Optional[float] = None
    energy_rms: Optional[float] = None         # loudness, 0 to 1
    pause_ratio: Optional[float] = None        # share of the recording that is silence, 0 to 1
    duration_seconds: Optional[float] = None

    @field_validator("pitch_mean_hz", "pitch_variability", "speaking_rate_wpm", "energy_rms", "pause_ratio",
                     "duration_seconds", mode="before")
    @classmethod
    def _impossible_means_unknown(cls, value: Any, info: Any) -> Optional[float]:
        # A faulty microphone reading must not get a whole message refused: the words may be a call for help.
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            return None
        if info.field_name in ("energy_rms", "pause_ratio") and value > 1:
            return None
        # Nobody speaks at 0 Hz or 0 words a minute. A zero here means that nothing was measured.
        if info.field_name in ("pitch_mean_hz", "speaking_rate_wpm") and value == 0:
            return None
        return float(value)


def _share(value: float, low: float, high: float) -> float:
    """0 at or below low, 1 at or above high, and in proportion in between."""
    return max(0.0, min(1.0, (value - low) / (high - low)))


def analyze_voice(voice: Optional[VoiceInput]) -> Dict[str, Any]:
    """The VoiceAnalysis part of a chat reply. stress_index is None whenever the sound says nothing clear about stress."""
    names = ("pitch_mean_hz", "pitch_variability", "speaking_rate_wpm", "energy_rms", "pause_ratio", "duration_seconds")
    metrics = {name: getattr(voice, name) if voice else None for name in names}
    result = {"available": False, "status": "NOT_PROVIDED", "description": "unknown", "stress_index": None,
              "summary": "No voice measurements were sent with this message.", "metrics": metrics}
    if all(value is None for value in metrics.values()):
        return result

    rate, movement, pauses = metrics["speaking_rate_wpm"], metrics["pitch_variability"], metrics["pause_ratio"]
    # Average pitch and loudness are shown but not judged: they depend mostly on the person and the microphone.
    if sum(value is not None for value in (rate, movement, pauses)) < 2:
        return {**result, "status": "NOT_ENOUGH_DATA",
                "summary": "Too little could be measured to describe how the voice sounded."}

    flat_signs = [text for found, text in (
        (rate is not None and rate <= 100, "slow speech"),
        (movement is not None and movement <= 12, "a pitch that hardly moves"),
        (pauses is not None and pauses >= 0.35, "long pauses"),
    ) if found]
    # At least one of these two exists, because two of the three numbers above were measured.
    parts = []
    if rate is not None:
        parts.append(_share(rate, 140, 200))
    if movement is not None:
        parts.append(_share(movement, 30, 70))
    stress = round(sum(parts) / len(parts), 2)

    if len(flat_signs) >= 2:
        # A flat voice can mean tired, sad, bored or simply quiet. It is not a sign of being calm, so no number is given.
        description, stress = "flat", None
        summary = f"The voice sounded flat ({' and '.join(flat_signs)})."
    elif stress >= 0.5:
        description, summary = "tense", "The voice sounded tense (fast speech or a pitch that moves a lot)."
    else:
        description, summary = "steady", "The voice sounded steady."
    return {**result, "available": True, "status": "MEASURED", "description": description, "stress_index": stress,
            "summary": f"{summary} {ROUGH_GUESS}"}
