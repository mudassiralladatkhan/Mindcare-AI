"""A small learned word model that supports the crisis rules.

Rules only find wording that somebody thought of. This model has learned from thousands of example messages which
words and word pieces tend to appear when someone is in danger, so it also reacts to new wording and spelling. It is a
plain weighted sum: no AI service, no network, about 40 kilobytes. frontend/src/crisis-words.js does exactly the same.

It is less reliable than the rules. On its own it only ever leads to a careful "I want to check on you".
Rebuild it with: python training/train_crisis_words.py
"""
from __future__ import annotations

import base64
import json
import math
import re
import zlib
from array import array
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Set

_WORD = re.compile(r"[^\s.,!?;:]+")
_SENTENCE_END = re.compile(r"[.!?;]+")
PART_WORDS = 30  # long messages are also read in parts, so that one important sentence is not drowned out


def _slot(piece: str, size: int) -> int:
    return zlib.crc32(piece.encode("utf-8", "replace")) % size


@lru_cache(maxsize=4096)
def _letter_slots(word: str, size: int) -> FrozenSet[int]:
    marked = f"<{word}>"
    return frozenset(_slot("c" + marked[i:i + n], size) for n in (3, 4, 5) for i in range(len(marked) - n + 1))


def slots(words: List[str], size: int) -> Set[int]:
    """The weights a text uses: one for each word, pair and triple of words, and for each piece of 3 to 5 letters inside
    a word (these handle odd spellings)."""
    found = {_slot("w" + phrase, size) for phrase in {" ".join(words[i:i + n]) for n in (1, 2, 3) for i in range(len(words) - n + 1)}}
    return found.union(*(_letter_slots(word, size) for word in set(words)))


def parts(clean_text: str) -> Iterable[List[str]]:
    """The whole message, and for longer ones also each group of neighbouring sentences."""
    words = _WORD.findall(clean_text)
    yield words
    if len(words) <= PART_WORDS:
        return
    group: List[str] = []
    for sentence in _SENTENCE_END.split(clean_text):
        new = _WORD.findall(sentence)
        if group and len(group) + len(new) > PART_WORDS:
            yield group
            group = []
        group = group + new
        while len(group) > PART_WORDS:  # a very long sentence without punctuation
            yield group[:PART_WORDS]
            group = group[PART_WORDS // 2:]
    if group:
        yield group


class WordModel:
    def __init__(self, data: Dict[str, Any]) -> None:
        self.weights = array("b", base64.b64decode(data["weights"]))
        self.scale, self.bias, self.threshold = data["scale"], data["bias"], data["threshold"]

    def _score_part(self, words: List[str]) -> float:
        if not words:
            return 0.0
        used = slots(words, len(self.weights))
        total = sum(self.weights[s] for s in used) * self.scale / math.sqrt(len(used)) + self.bias
        return 1 / (1 + math.exp(-max(-30.0, min(30.0, total))))

    def score(self, clean_text: str) -> float:
        """0 to 1: how much the wording resembles messages from people in danger. Not a probability."""
        return max(self._score_part(words) for words in parts(clean_text))

    def worrying(self, clean_text: str) -> bool:
        return self.score(clean_text) >= self.threshold


def load_model(folder: Path) -> WordModel:
    return WordModel(json.loads((folder / "crisis_words.json").read_text(encoding="utf-8")))
