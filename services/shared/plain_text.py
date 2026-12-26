"""A light clean-up of a message, for word patterns that only choose a reply.

crisis_rules.normalise changes much more: it turns slang, Hindi and similar words into one form and drops filler words.
That suits the crisis rules, but ordinary word patterns would no longer recognise what the person wrote.
"""
from __future__ import annotations

import re
import unicodedata

_CHANGES = [(re.compile(a), b) for a, b in [
    (r"[\u2018\u2019\u02bc\u0060\u00b4\u2032']", r""),
    (r"\u2026|\.{2,}|[\u2013\u2014]", r" , "),
    (r"[\r\n\u0964]+", r" . "),
    (r'''[\"\u201c\u201d*_~<>()\[\]{}#|/\\\u200b-\u200d\ufeff-]+''', r" "),
    (r"([a-z])\1{2,}", r"\1"),
    (r"\s+", r" "),
    (r"\bdo not\b|\bdonot\b|\bdnt\b|\bdon t\b|\bdont not\b", r"dont"),
    (r"\bdid not\b|\bdidn t\b", r"didnt"),
    (r"\bdoes not\b|\bdoesn t\b", r"doesnt"),
    (r"\bwill not\b|\bwon t\b", r"wont"),
    (r"\bcan not\b|\bcannot\b|\bcan t\b|\bcnt\b", r"cant"),
    (r"\bcould not\b", r"couldnt"),
    (r"\bwould not\b", r"wouldnt"),
    (r"\bshould not\b", r"shouldnt"),
    (r"\bis not\b", r"isnt"),
    (r"\bare not\b", r"arent"),
    (r"\bwas not\b", r"wasnt"),
    (r"\bwere not\b", r"werent"),
    (r"\bhave not\b", r"havent"),
    (r"\bhas not\b", r"hasnt"),
    (r"\bi am\b|\biam\b|\bi m\b|\bam i\b", r"im"),
    (r"\bi have been\b|\bi ve been\b", r"ive been"),
    (r"\bit is\b", r"its"),
    (r"\bi will\b|\bi ll\b", r"ill"),
    (r"\bwan+a\b|\bwant 2\b|\bwnt to\b|\bwanting to\b|\bwant too\b", r"want to"),
    (r"\bgon+a\b|\bgun+a\b|\bgoing 2\b", r"going to"),
    (r"\bgotta\b", r"got to"),
    (r"\btry(?:ing)?na\b", r"trying to"),
    (r"\bmy self\b|\bmyslef\b|\bmysef\b|\bmyelf\b|\bmyseld\b|\bmyself self\b", r"myself"),
    (r"\bself(?: |-)?harm", r"self harm"),
    (r"\b(?:suicde|sucide|suiside|sucied|suicied|suecide|suicid|suacide|sucicide|suicie|suisude|suside|suicidee)\b", r"suicide"),
    (r"\b(?:sucidal|suicidle|suisidal|suicudal|sucidial|suicidial|suicadal|suicdal|suicideal)\b", r"suicidal"),
    (r"\bcommited\b|\bcomitted\b", r"committed"),
    (r"\bcomit\b|\bcommmit\b", r"commit"),
]]


def plain(text: str) -> str:
    """Lower case, no apostrophes, and one form for short forms ("I do not" and "i dont" become the same)."""
    out = unicodedata.normalize("NFKC", text or "").lower()
    for pattern, replacement in _CHANGES:
        out = pattern.sub(replacement, out)
    return out.strip()
