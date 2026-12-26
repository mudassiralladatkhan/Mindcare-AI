"""Independent Crisis & Safety Service.

Directly reuses the audited rules & word model in `services/shared/crisis_rules.py`, `helplines.json`,
and `sensitive_topics.py`. An ordinary LLM call can NEVER cancel or override a safety decision.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.core.config import SHARED_DIR

if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

import crisis_rules  # type: ignore  # noqa: E402
from plain_text import plain  # type: ignore  # noqa: E402
from sensitive_topics import SENSITIVE_TEXTS, find_topic  # type: ignore  # noqa: E402


@dataclass
class SafetyEvaluation:
    level: str  # CRITICAL, HIGH, CHECK_IN, SAFE
    detected: bool
    category: Optional[str]
    kind: Optional[str]
    trigger_text: Optional[str]
    sensitive_topic: Optional[str]
    alert: Optional[Dict[str, Any]]
    sensitive_response: Optional[str]
    context_note: Optional[str]
    helplines: List[Dict[str, Any]]


def load_helplines(country_code: str = "IN") -> List[Dict[str, Any]]:
    data = json.loads((SHARED_DIR / "helplines.json").read_text(encoding="utf-8"))
    # The numbers in helplines.json only work inside India. For anyone elsewhere, showing those
    # numbers would point them at a line they cannot actually call, so point them at a directory
    # of real local helplines instead of pretending an Indian number will work for them.
    if (country_code or "IN").strip().upper() != "IN":
        intl = data.get("international") or {}
        return [
            {
                "id": "international",
                "name": intl.get("name", "Outside India"),
                "number": None,
                "tel": None,
                "hours": "Varies by country",
                "always_open": True,
                "description": intl.get(
                    "description", "Find a free, confidential crisis line for your country."
                ),
                "source": intl.get("url", "https://findahelpline.com"),
            }
        ]
    return list(data.get("helplines", []))


def evaluate_safety(
    text: str,
    *,
    mood_score: Optional[int] = None,
    recent_crisis_active: bool = False,
    warning_signs: Optional[List[str]] = None,
    country_code: str = "IN",
) -> SafetyEvaluation:
    """Evaluate safety deterministically, combining rules, word model, mood signal, and sensitive topics."""
    raw = (text or "").strip()
    result = crisis_rules.check_text(raw)

    # Mood rating of 1 warrants a gentle check-in even without explicit text triggers
    if result.level == "SAFE" and mood_score is not None and mood_score <= 1:
        result = crisis_rules.CrisisResult(
            level="CHECK_IN",
            category="SELF",
            kind="LOW_MOOD_SCALE",
            matched="Mood rated 1 out of 10",
        )

    context_note: Optional[str] = None
    if result.level == "CHECK_IN" and recent_crisis_active:
        # Context-aware escalation: repeat soft signals after a recent alert escalate to HIGH
        result = crisis_rules.CrisisResult(
            level="HIGH",
            category=result.category or "SELF",
            kind=result.kind or "CONTEXT_ESCALATION",
            matched=result.matched,
        )
        context_note = "Escalated due to recent safety alert within the current session."
    elif result.level == "SAFE" and recent_crisis_active:
        # Even a message with no crisis signal of its own (e.g. "I guess I'm just tired") should
        # not fall straight back to ordinary recommendations while a CRITICAL/HIGH alert from this
        # conversation is still recent. Give it a gentle check-in instead of silently dropping it.
        result = crisis_rules.CrisisResult(
            level="CHECK_IN",
            category="SELF",
            kind="CONTEXT_ESCALATION",
        )
        context_note = "Checking in after a recent safety alert within the current session."

    alert = crisis_rules.build_alert(result) if result.level in ("CRITICAL", "HIGH", "CHECK_IN") else None

    # crisis_rules already recognizes bereavement-by-suicide wording as category BEREAVEMENT; pass
    # that along so find_topic gives the dedicated grief response instead of falling through to a
    # generic one (previously omitted, which silently dropped the grief-specific reply).
    bereaved = result.category == "BEREAVEMENT"
    topic = find_topic(plain(raw), list(warning_signs or []), bereaved=bereaved) if raw else None
    sensitive_response = SENSITIVE_TEXTS[topic][0] if topic and topic in SENSITIVE_TEXTS else None

    helplines = load_helplines(country_code)
    if alert and alert.get("helplines"):
        selected = alert["helplines"]
    else:
        selected = [h for h in helplines if h.get("id") in ("emergency", "telemanas", "vandrevala")]

    return SafetyEvaluation(
        level=result.level,
        detected=result.detected,
        category=result.category,
        kind=result.kind,
        trigger_text=(result.matched or raw[:240]) if result.level != "SAFE" else None,
        sensitive_topic=topic,
        alert=alert,
        sensitive_response=sensitive_response,
        context_note=context_note,
        helplines=selected,
    )
