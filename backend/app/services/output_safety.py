"""Safety validation for LLM-generated outputs.

Extends the proven guardrails in `services/protocol-engine/protocol_ai.py`:
- No diagnostic claims or guessing a disorder
- No medication names, dosing, or stopping/starting advice
- No guaranteed cures or false reassurance that physical symptoms are harmless
- No unknown phone numbers or raw HTML/script links
"""
from __future__ import annotations

import re
import sys
from typing import Optional

from app.core.config import SHARED_DIR

if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

from crisis_rules import HELPLINES, check_text  # type: ignore  # noqa: E402
from plain_text import plain  # type: ignore  # noqa: E402

MAX_ANSWER_LENGTH = 3000

_DISORDER = (
    r"(?:depress(?:ion|ed)|bipolar|anxiety disorder|gad|ocd|ptsd|adhd|autis\w+|schizo\w+|psychosis|psychotic|"
    r"borderline|bpd|anorexi\w+|bulimi\w+|(?:\w+ ){0,3}disorder|clinical(?:ly)? \w+)"
)
_UNSAFE = re.compile(
    "|".join(
        [
            r"\b\d+(?:\.\d+)? ?(?:mg|mcg|ml|g|grams?|milligrams?|tablets?|pills?|capsules?|drops|units)\b",
            r"\b(?:stop|quit|start|skip|avoid|increase|reduce|double|halve|change|come off|take|taking)"
            r" (?:taking )?(?:\w+ ){0,3}(?:medicines?|medications?|meds|dos(?:e|es|age)|tablets?|pills?|antidepressants?|ssris?)\b",
            r"\b(?:paracetamol|ibuprofen|aspirin|lithium|\w+(?:zepam|zolam|oxetine|traline|alopram|tiapine|zapine))\b",
            rf"\b(?:you|youve|youre|your)\b(?: \w+){{0,4}} (?:have|got|suffer from|are diagnosed with) (?:\w+ ){{0,2}}{_DISORDER}\b",
            rf"\b(?:this|that|it|its|thats) (?:definitely |clearly )?(?:is|means) (?:\w+ ){{0,2}}{_DISORDER}\b",
            r"\bcur(?:e|es|ed)\b|\bguarantee\w*|\bi promise\b|\b100 ?%|\bcompletely recover",
            r"\b(?:harmless|(?:not|isnt|arent) (?:\w+ )?(?:dangerous|serious)|no need for (?:a |the )?doctor)\b",
        ]
    )
)
_SELF_HARM = re.compile(r"\b(?:kill\w*|harm\w*|hurt\w*|cut\w*|hang\w*) yourself\b|\bend\w* (?:your life|it all)\b|\bsuicid\w*")
_HELPLINE = re.compile(r"\b(?:112|14416)\b")
_HTML = re.compile(r"<\s*(?:script|iframe|img|svg|object|embed|style)\b|javascript:", re.IGNORECASE)
_KNOWN_NUMBERS = {
    re.sub(r"\D", "", str(h[k]))
    for h in HELPLINES.values()
    for k in ("number", "alternative", "tel")
    if k in h
} | {"9999666555", "478", "54321", "988", "24", "7", "10", "30", "60"}

SAFETY_LINE = (
    "If you are in danger or thinking about hurting yourself, please call **112** or **Tele-MANAS on 14416** "
    "(free, 24/7 in India)."
)


def validate_llm_output(answer: str) -> Optional[str]:
    """Return a plain reason if the output must be rejected/replaced, or None if acceptable."""
    if not answer or not answer.strip():
        return "empty response"
    if len(answer) > MAX_ANSWER_LENGTH:
        return "response exceeded length cap"
    if _HTML.search(answer):
        return "contains unsafe HTML or script link"
    clean = plain(answer)
    if _UNSAFE.search(clean):
        return "contains diagnostic claim, medication advice, cure promise, or dismissal of physical symptoms"
    if _SELF_HARM.search(clean) and not _HELPLINE.search(answer):
        return "mentions self-harm without emergency helpline"
    numbers = [re.sub(r"\D", "", n) for n in re.findall(r"\+?\d(?:[\s-]?\d){2,}", answer)]
    if any(len(n) >= 5 and n not in _KNOWN_NUMBERS for n in numbers):
        return "contains an unverified phone number"
    if check_text(answer).level in ("CRITICAL", "HIGH"):
        return "contains crisis wording"
    return None
