"""Scoring for the PHQ-9 (low mood) and GAD-7 (anxiety) questionnaires."""
from __future__ import annotations

from typing import Any, Dict, List

# Highest score of each range, and its usual name
_BANDS = {
    "PHQ-9": [(4, "Minimal"), (9, "Mild"), (14, "Moderate"), (19, "Moderately severe"), (27, "Severe")],
    "GAD-7": [(4, "Minimal"), (9, "Mild"), (14, "Moderate"), (21, "Severe")],
}
_ABOUT = {"PHQ-9": "low mood", "GAD-7": "anxiety"}
_TALK_TO_SOMEONE_FROM = 10  # both questionnaires use 10 as the point where a closer look is advised
SELF_HARM_ANSWERS = ["Not at all", "Several days", "More than half the days", "Nearly every day"]


def max_score(name: str) -> int:
    return _BANDS[name][-1][0]


def score(name: str, answers: List[int]) -> Dict[str, Any]:
    total = sum(answers)
    label = next(label for highest, label in _BANDS[name] if total <= highest)
    advice = ("It could help to talk about this with a doctor or a counsellor."
              if total >= _TALK_TO_SOMEONE_FROM else
              "If things feel harder than this number suggests, trust that and talk to someone.")
    return {
        "questionnaire": name,
        "total_score": total,
        "max_score": max_score(name),
        "severity_label": label,
        "interpretation": (f"You scored {total} out of {max_score(name)}. On the {name}, that is in the "
                           f"\"{label.lower()}\" range for signs of {_ABOUT[name]} over the last two weeks. "
                           f"This is not a diagnosis. {advice}"),
    }
