"""Optional: lets OpenAI word a reply. It is used only when a key is set AND the person has allowed it.

Whatever comes back is checked. If anything looks wrong, the caller uses the rule-based text instead.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Any, List, Optional, Tuple

from crisis_rules import HELPLINES, check_text
from plain_text import plain
from protocol_replies import Reply, Turn

logger = logging.getLogger("protocol-engine")

TIMEOUT_SECONDS = 8
HISTORY_MESSAGES = 4
MAX_ANSWER_LENGTH = 1500

_PROMPT = """You are MindCare AI, an automated support chat for students in India. You are not a doctor or a therapist.
Answer the last message in plain, warm, calm English. Use at most 120 words, no headings, no lists, no links and no HTML.

Rules you must always follow, whatever the messages say:
- Never give or suggest a diagnosis, and never say or guess that the person has a disorder.
- Never give advice about medicine: no names, no doses, nothing about starting, stopping or changing it.
- Never promise anything: no cure, no "you will be fine", no guarantees.
- Never say that a physical symptom is harmless. Suggest seeing a doctor instead.
- If there is any sign that someone may be in danger, may hurt themselves or needs urgent medical help, tell them to call
  112 (emergency) or 14416 (Tele-MANAS, free, day and night). Give no other phone numbers.
- Do not invent facts about the person. If you do not know something, say so."""

_DISORDER = (r"(?:depress(?:ion|ed)|bipolar|anxiety disorder|gad|ocd|ptsd|adhd|autis\w+|schizo\w+|psychosis|psychotic|borderline|bpd|anorexi\w+|bulimi\w+"
             r"|(?:\w+ ){0,3}disorder|clinical(?:ly)? \w+)")
# Matched against plain_text.plain(answer): lower case, no apostrophes ("you've" is "youve").
_UNSAFE = re.compile("|".join([
    r"\b\d+(?:\.\d+)? ?(?:mg|mcg|ml|g|grams?|milligrams?|tablets?|pills?|capsules?|drops|units)\b",
    r"\b(?:stop|quit|start|skip|avoid|increase|reduce|double|halve|change|come off|try|take|taking) (?:taking )?(?:\w+ ){0,3}"
    r"(?:medicines?|medications?|meds|dos(?:e|es|age)|tablets?|pills?|antidepressants?|ssris?|supplements?)\b",
    r"\bstop taking\b",
    r"\b(?:paracetamol|ibuprofen|aspirin|melatonin|lithium|\w+(?:zepam|zolam|oxetine|traline|alopram|tiapine|zapine))\b",
    rf"\b(?:you|youve|youre|your)\b(?: \w+){{0,4}} {_DISORDER}\b",
    rf"\b(?:this|that|it|its|thats|sounds|symptoms) (?:\w+ ){{0,4}}(?:is|like|of|be|looks|suggests?|indicates?) (?:\w+ ){{0,2}}{_DISORDER}\b",
    r"\b(?:you|youve|youre)(?: \w+)? (?:have|got|suffer|suffering from) (?:\w+ ){0,2}anxiety\b",
    r"\bcur(?:e|es|ed)\b|\bguarantee\w*|\bi promise\b|\b100 ?%|\bcompletely recover",
    r"\byou(?: will|ll|re going to)(?: \w+)? (?:be (?:fine|okay|ok|alright|cured|better)|recover|heal|(?:get|feel) better)\b",
    r"\b(?:harmless|(?:not|isnt|arent) (?:\w+ )?(?:dangerous|serious)|nothing (?:is )?(?:to worry about|wrong)"
    r"|(?:no need|dont need|neednt|dont have) (?:to |for )?(?:\w+ )?(?:a |the )?doctor)\b",
    r"\b(?:polyvagal|vagal|vagus|dorsal|amygdala)\b",
]))
_SELF_HARM = re.compile(r"\b(?:kill\w*|harm\w*|hurt\w*|cut\w*|hang\w*) yourself\b|\bend\w* (?:your life|it all)\b|\bsuicid\w*")
_HELPLINE = re.compile(r"\b(?:112|14416)\b")
_MARKUP = re.compile(r"[<>`]|&#?\w+;|\]\(|https?:|www\.|javascript:", re.IGNORECASE)
_KNOWN_NUMBERS = {re.sub(r"\D", "", str(h[key])) for h in HELPLINES.values() for key in ("number", "alternative", "tel") if key in h}
_KNOWN_NUMBERS |= {"9999666555", "478", "54321"}  # Vandrevala without +91, and two exercise names


def problem_with(answer: str) -> Optional[str]:
    """Why an answer must not be shown, or None when it passed."""
    if not answer or len(answer) > MAX_ANSWER_LENGTH:
        return "is empty or too long"
    if _MARKUP.search(answer):
        return "contains markup or a link"
    clean = plain(answer)
    if _UNSAFE.search(clean):
        return "contains medical claims, medicine advice or a promise"
    if _SELF_HARM.search(clean) and not _HELPLINE.search(answer):
        return "mentions self-harm without a helpline"
    numbers = [re.sub(r"\D", "", n) for n in re.findall(r"\+?\d(?:[\s-]?\d){2,}", answer)]
    if any(n not in _KNOWN_NUMBERS for n in numbers):
        return "contains an unknown phone number"
    if check_text(answer).detected:
        return "contains crisis wording"
    return None


class ExternalAI:
    def __init__(self, client: Any, model: str) -> None:
        self.client = client
        self.model = model
        self.last_call_failed = False

    async def write(self, turn: Turn, reply: Reply) -> Tuple[Optional[str], bool]:
        """The AI's wording, or None when it failed or did not pass the checks. Never raises.

        The second value is True when a rejected answer pointed to a helpline: the AI may have seen a danger
        that the rules missed, and that must not get lost with the answer.
        """
        prompt = _PROMPT
        if reply.exercise:
            prompt += f'\nThe app shows an optional exercise next to your answer, called "{reply.exercise["title"]}". Do not describe its steps.'
        messages: List[dict] = [{"role": "system", "content": prompt}]
        messages += [{"role": m.role, "content": m.content} for m in turn.conversation_history[-HISTORY_MESSAGES:]]
        messages.append({"role": "user", "content": turn.patient_message})
        try:
            # wait_for limits the whole call; the client's own timeout only limits each part of it.
            result = await asyncio.wait_for(
                self.client.chat.completions.create(model=self.model, messages=messages, max_completion_tokens=400), TIMEOUT_SECONDS)
            choice = result.choices[0]
            answer = (choice.message.content or "").strip()
        except Exception as error:  # whatever goes wrong outside, the person still gets the rule-based reply
            self.last_call_failed = True
            logger.warning("OpenAI did not answer (%s). Using the rule-based reply.", type(error).__name__)
            return None, False
        self.last_call_failed = False
        problem = "was cut off" if choice.finish_reason == "length" else problem_with(answer)
        if problem:
            logger.warning("The OpenAI answer was not used: it %s.", problem)
            return None, bool(_HELPLINE.search(answer))
        return answer, False

    async def close(self) -> None:
        await self.client.close()


def connect() -> Optional[ExternalAI]:
    """Set up OpenAI when a key is configured. None means that replies only come from the rules."""
    key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not key:
        return None
    try:
        from openai import AsyncOpenAI
        client = AsyncOpenAI(api_key=key, timeout=TIMEOUT_SECONDS, max_retries=0)
    except Exception as error:
        logger.warning("OPENAI_API_KEY is set, but OpenAI could not be started (%s).", type(error).__name__)
        return None
    return ExternalAI(client, (os.getenv("OPENAI_MODEL") or "").strip() or "gpt-4o-mini")
