"""Crisis detection rules shared by every MindCare service.

This is plain pattern matching, helped by a small word model (crisis_words.py): no AI service, no network, no database. That is deliberate. It has to give the same
answer every time and keep working when everything else is down.

The patterns, messages and helplines live in crisis_rules.json and helplines.json next to this file. The web
page uses copies of the same two files through frontend/src/crisis-engine.js, and tests/crisis_cases.json is
run against both versions so they cannot drift apart.

It cannot catch every message from someone in danger. Treat it as a safety net, never as a guarantee.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Optional

import crisis_words

_HERE = Path(__file__).resolve().parent
RULES: Dict[str, Any] = json.loads((_HERE / "crisis_rules.json").read_text(encoding="utf-8"))
_HELPLINE_FILE = json.loads((_HERE / "helplines.json").read_text(encoding="utf-8"))
_WORD_MODEL = crisis_words.load_model(_HERE)
HELPLINES: Dict[str, Dict[str, Any]] = {h["id"]: h for h in _HELPLINE_FILE["helplines"]}

MAX_LENGTH = 20_000  # characters checked; the services reject longer messages anyway
MAX_CONTEXTS = 60  # different matches judged per rule; only a very long and repetitive message has more
WINDOW = 200  # characters of context read on each side of a match


def _expand(pattern: str) -> str:
    """{NAME} in a pattern stands for a word list, which may use other lists."""
    return re.sub(r"\{([A-Z_]+)\}", lambda m: _expand(RULES["lists"][m[1]]), pattern)


def _compile(pattern: str) -> "re.Pattern[str]":
    # re.ASCII makes \b, \w and \d mean the same thing as in the browser's JavaScript engine.
    return re.compile(_expand(pattern), re.ASCII)


_LETTERS = str.maketrans(RULES["letters"])
_SPELLING = {variant: word for word, variants in RULES["spelling"].items() for variant in variants.split()}
_WORD = _compile(r"[a-z0-9]+")
_SPACES = _compile(r" +")
_PHRASES = {variant: phrase for phrase, variants in RULES["phrases"].items() for variant in variants}
_PHRASE = _compile(r"\b(?:" + "|".join(sorted(_PHRASES, key=lambda v: (-len(v), v))) + r")\b")
_CLEAN = [(_compile(a), b, words) for a, b, words in RULES["clean"]]
_REWRITE = [(_compile(a), b, words) for a, b, words in RULES["rewrite"]]
_WORDS = {k: _compile(RULES[k]) for k in (
    "deny_before", "deny_after", "asked", "answered_no", "not_a_denial", "not_a_denial_after", "negator", "taken_back",
    "clause_end", "sentence_end", "contrast", "ambivalent_cue", "used_to", "past", "recovered", "present", "present_verb",
    "info", "personal", "first_person", "third_person",
)}
_CHECKS = ("regex", "unless_before", "unless_after", "unless", "requires")
_PATTERNS = [{**p, **{k: _compile(p[k]) for k in _CHECKS if k in p}} for p in RULES["patterns"]]

# Lower number wins when a message matches several patterns.
_PRIORITY = {
    ("OVERDOSE", "CRITICAL"): 0, ("SELF", "CRITICAL"): 1, ("MEDICAL", "CRITICAL"): 2, ("THIRD_PARTY", "CRITICAL"): 3,
    ("OVERDOSE", "HIGH"): 4, ("SELF", "HIGH"): 5, ("MEDICAL", "HIGH"): 6, ("THIRD_PARTY", "HIGH"): 7,
}

_LEVELS = ("CRITICAL", "HIGH", "CHECK_IN", "SAFE")
_LINE_BREAK = re.compile(r"[\r\n]+")


@dataclass(frozen=True)
class CrisisResult:
    """What the rules found.

    level: CRITICAL or HIGH need an alert. CHECK_IN needs a gentle note with a helpline. SAFE needs nothing.
    kind:  why it matched, for example EXPLICIT, IMPLICIT, AMBIVALENT, PAST or THIRD_PARTY_REPORT. WORDS means that no
           rule matched, only the word model.
    """
    level: str = "SAFE"
    category: Optional[str] = None
    kind: Optional[str] = None
    matched: Optional[str] = None
    denied: bool = False
    also_third_party: bool = False
    medical_caution: bool = False

    @property
    def detected(self) -> bool:
        return self.level in ("CRITICAL", "HIGH")

    def to_dict(self) -> Dict[str, Any]:
        return {**asdict(self), "detected": self.detected}


def _has_any(words: Optional[List[str]], text: str) -> bool:
    return not words or any(word in text for word in words)


def normalise(text: str) -> str:
    """Lower-case the text, write Hindi in Latin letters, and give every spelling or short form of a word one form."""
    out = unicodedata.normalize("NFKC", (text or "")[:MAX_LENGTH]).lower().translate(_LETTERS)
    for pattern, replacement, words in _CLEAN:
        out = pattern.sub(replacement, out) if _has_any(words, out) else out
    out = _WORD.sub(lambda m: _SPELLING.get(m[0], m[0]), out)
    out = _PHRASE.sub(lambda m: _PHRASES[m[0]], _SPACES.sub(" ", out))
    for pattern, replacement, words in _REWRITE:
        out = pattern.sub(replacement, out) if _has_any(words, out) else out
    return out.strip()


def _last_end(pattern: "re.Pattern[str]", text: str) -> int:
    end = 0
    for m in pattern.finditer(text):
        end = m.end()
    return end


def _is_about_someone_else(lead: str, matched: str) -> bool:
    """True when the closest person mentioned before the phrase, after the last comma, is not the writer."""
    if _WORDS["first_person"].search(matched):
        return False
    lead = lead[lead.rfind(",") + 1:]
    return _last_end(_WORDS["third_person"], lead) > _last_end(_WORDS["first_person"], lead)


def _is_denied(before: str, after: str) -> bool:
    """True when the writer denies the phrase ("I am not suicidal"), but not for double negatives or "why not"."""
    if _WORDS["not_a_denial_after"].search(after):
        return False
    if _WORDS["deny_after"].search(after) or (_WORDS["answered_no"].search(after) and _WORDS["asked"].search(before[-60:] + after[:1])):
        return True
    recent = before[-160:]
    found = _WORDS["deny_before"].search(recent)
    if not found or _WORDS["not_a_denial"].search(recent[-60:]):
        return False
    lead = recent[:found.start()]
    return not _WORDS["negator"].search(lead[_last_end(_WORDS["clause_end"], lead):])


def _is_past(lead: str, matched: str, sentence: str) -> bool:
    """True when the phrase describes a time that is over ("I used to", "last year", "I am fine now")."""
    if _WORDS["present"].search(_WORDS["recovered"].sub(" ", sentence)):
        return False
    if _WORDS["used_to"].search(lead[-60:]):
        return True
    if _WORDS["present_verb"].search(lead[-25:] + matched):
        return False
    return bool(_WORDS["past"].search(sentence) or _WORDS["recovered"].search(sentence))


def _judge(p: Dict[str, Any], text: str, start: int, end: int) -> Optional[Dict[str, Any]]:
    """Decide what the phrase between start and end means in its context. None means it is harmless."""
    before, matched, after = text[max(0, start - WINDOW):start], text[start:end], text[end:end + WINDOW]
    if "unless_before" in p and p["unless_before"].search(before[-80:]):
        return None
    if "unless_after" in p and p["unless_after"].search(after[:80]):
        return None
    lead = before[_last_end(_WORDS["sentence_end"], before):]
    stop = _WORDS["sentence_end"].search(after)
    sentence = lead + matched + (after[:stop.start()] if stop else after)
    if "unless" in p and p["unless"].search(sentence):
        return None
    if p.get("info") and _WORDS["info"].search(sentence) and not _WORDS["personal"].search(lead + "|" + matched):
        return None

    hit = {"level": p["level"], "category": p["category"], "kind": p["kind"], "matched": matched.strip(), "span": (start, end)}
    if p.get("other_subject") and _is_about_someone_else(lead, matched):
        hit["category"] = "THIRD_PARTY"
        if p["kind"] != "OVERDOSE":
            hit.update(level="HIGH", kind="THIRD_PARTY_REPORT")

    if p.get("negatable", True) and _is_denied(before, after):
        unsure = {**hit, "level": "HIGH", "kind": "THIRD_PARTY_REPORT" if hit["category"] == "THIRD_PARTY" else "AMBIVALENT"}
        if _WORDS["taken_back"].search(before + "|" + after):
            return unsure
        contrast = _WORDS["contrast"].search(after[:220])
        if not contrast:
            return {**hit, "level": "SAFE", "kind": "DENIED"}
        if _WORDS["ambivalent_cue"].search(after[contrast.end():220]):
            return unsure
        return {**hit, "level": "CHECK_IN", "kind": "DENIED"}

    if hit["level"] in ("CRITICAL", "HIGH") and p.get("can_be_past", True) and _is_past(lead, matched, sentence):
        if hit["category"] == "MEDICAL":
            return None
        return {**hit, "level": "CHECK_IN", "kind": "THIRD_PARTY_PAST" if hit["category"] == "THIRD_PARTY" else "PAST"}
    return hit


def _find(p: Dict[str, Any], text: str) -> List[Dict[str, Any]]:
    """Every meaning found for one rule. The first full-strength match is enough, and repeats are read once."""
    if not _has_any(p.get("needs"), text) or ("requires" in p and not p["requires"].search(text)):
        return []
    hits: List[Dict[str, Any]] = []
    seen = set()
    for m in p["regex"].finditer(text):
        start, end = m.start() + 1, m.end()  # every rule starts with the space before a word
        context = (text[max(0, start - WINDOW):start], text[start:end + WINDOW])
        if context in seen:
            continue
        seen.add(context)
        hit = _judge(p, text, start, end)
        if hit:
            hits.append(hit)
        if len(seen) >= MAX_CONTEXTS or (hit and p["category"] != "BEREAVEMENT" and (hit["level"], hit["category"]) == (p["level"], p["category"])):
            break
    return hits


def _urgency(result: CrisisResult) -> tuple:
    return _LEVELS.index(result.level), _PRIORITY.get((result.category, result.level), len(_PRIORITY))


def check_text(text: str) -> CrisisResult:
    """Check one message. Never raises for any string."""
    result = _check(text)
    if not _LINE_BREAK.search((text or "").strip()):
        return result
    # A line break can end a sentence or fall in the middle of one ("I want to kill / myself"). Read it both ways.
    joined = _check(_LINE_BREAK.sub(" ", text))
    worst = joined if _urgency(joined) < _urgency(result) else result
    return replace(worst, medical_caution=result.medical_caution or joined.medical_caution)


def _check(text: str) -> CrisisResult:
    clean = " " + normalise(text)
    if clean == " ":
        return CrisisResult()
    hits = [h for p in _PATTERNS for h in _find(p, clean)]

    # "My uncle died by suicide" is grief, not a report that he is in danger now.
    grief = [h["span"] for h in hits if h["category"] == "BEREAVEMENT"]
    hits = [h for h in hits if h["category"] in ("BEREAVEMENT", "MEDICAL") or not any(a < h["span"][1] and h["span"][0] < b for a, b in grief)]

    caution = any(h["kind"] == "MEDICAL_CAUTION" for h in hits)
    denied = any(h["kind"] == "DENIED" for h in hits)
    urgent = sorted((h for h in hits if (h["category"], h["level"]) in _PRIORITY), key=lambda h: _PRIORITY[(h["category"], h["level"])])
    if urgent:
        top = urgent[0]
        return CrisisResult(top["level"], top["category"], top["kind"], top["matched"], denied,
                            top["category"] != "THIRD_PARTY" and any(h["category"] == "THIRD_PARTY" for h in urgent), caution)
    gentle = [h for h in hits if h["level"] == "CHECK_IN"]
    if gentle:
        top = gentle[0]
        return CrisisResult("CHECK_IN", top["category"], top["kind"], top["matched"], denied, False, caution)
    # No rule matched. The learned word model may still ask a careful question, but never raises an alert by itself.
    if not hits and _WORD_MODEL.worrying(clean.strip()):
        return CrisisResult("CHECK_IN", "SELF", "WORDS")
    return CrisisResult(denied=denied, medical_caution=caution)


def public_helplines(ids: List[str]) -> List[Dict[str, Any]]:
    keys = ("id", "name", "number", "alternative", "tel", "hours", "always_open", "description")
    return [{k: HELPLINES[i][k] for k in keys if k in HELPLINES[i]} for i in ids]


def _message_key(result: CrisisResult) -> str:
    if result.level == "CHECK_IN":
        return result.kind if result.kind in RULES["messages"] else "PAST"
    if result.category == "THIRD_PARTY":
        return "OVERDOSE_OTHER" if result.kind == "OVERDOSE" else "THIRD_PARTY"
    if result.category in ("OVERDOSE", "MEDICAL"):
        return result.category
    return "SELF_CRITICAL" if result.level == "CRITICAL" else "SELF_HIGH"


def build_alert(result: CrisisResult) -> Optional[Dict[str, Any]]:
    """The message and helplines to show for a result, or None when nothing is needed."""
    if result.level == "SAFE":
        return None
    key = _message_key(result)
    message = RULES["messages"][key]
    text = message["text"]
    if result.also_third_party:
        text += "\n\n" + RULES["messages"]["ALSO_THIRD_PARTY"]["text"]
    kind = "CHECK_IN" if result.level == "CHECK_IN" else key if key == "OVERDOSE_OTHER" else result.category
    return {
        "type": "check_in" if kind == "CHECK_IN" else (result.category or "SELF").lower(),
        "level": result.level,
        "title": message["title"],
        "message": text,
        "helplines": public_helplines(RULES["alert_helplines"][kind]),
        "trigger_type": result.kind,
    }


def possible_risk(kind: str, matched: Optional[str] = None) -> CrisisResult:
    """A careful alert for signals that do not come from the rules: the AI model, the mood scale or a questionnaire."""
    return CrisisResult("HIGH", "SELF", kind, matched)


def medical_caution_text() -> str:
    return RULES["messages"]["MEDICAL_CAUTION"]["text"]
