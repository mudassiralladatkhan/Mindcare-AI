"""Teaches the small word model behind the crisis check (services/shared/crisis_words.py).

    python -m pip install numpy
    python training/train_crisis_words.py

It reads training/crisis_examples.json and writes services/shared/crisis_words.json and its copy for the web page.
Add messages that were missed or wrongly flagged to the examples and run it again. The printed scores come from
examples that were kept out of training, so they are honest, but the examples were written for this project, not
collected from real people. Real messages will be harder.
"""
from __future__ import annotations

import base64
import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "shared"))
from crisis_rules import normalise  # noqa: E402
from crisis_words import WordModel, parts, slots  # noqa: E402

SIZE = 1 << 15      # number of weights; pieces share them by hashing
FALSE_ALARMS = 0.02  # the threshold is set so that about 2 in 100 harmless examples would be flagged


def prepare(examples):
    """Each example becomes the list of weights its words use. Harmless long messages are also learned in parts."""
    rows, labels = [], []
    for e in examples:
        danger = "SAFE" not in e["ok"]
        for i, words in enumerate(parts(normalise(e["text"]))):
            if words and (i == 0 or not danger):  # we don't know which part of a dangerous message is the important one
                rows.append(np.fromiter(slots(words, SIZE), dtype=np.int64))
                labels.append(float(danger))
    return rows, labels


def train(rows, labels, rounds=20, seed=0):
    """Logistic regression, one example at a time, with steps that shrink for weights that were already adjusted a lot."""
    rng, w, seen = np.random.default_rng(seed), np.zeros(SIZE), np.full(SIZE, 1e-6)
    bias, bias_seen = 0.0, 1e-6
    for _ in range(rounds):
        for i in rng.permutation(len(rows)):
            row = rows[i]
            size = len(row) ** -0.5
            error = 1 / (1 + np.exp(-np.clip(w[row].sum() * size + bias, -30, 30))) - labels[i]
            step = error * size + 2e-5 * w[row]
            seen[row] += step * step
            w[row] -= 0.3 * step / np.sqrt(seen[row])
            bias_seen += error * error
            bias -= 0.1 * error / bias_seen ** 0.5
    return w, bias


def pack(w, bias, threshold):
    limit = np.quantile(np.abs(w[w != 0]), 0.999)
    whole = np.clip(np.round(w / limit * 127), -127, 127).astype(np.int8)
    return {"about": "Made by training/train_crisis_words.py. Do not edit by hand.", "scale": limit / 127, "bias": bias,
            "threshold": threshold, "weights": base64.b64encode(whole.tobytes()).decode("ascii")}


def scores(model, examples):
    return np.array([model.score(normalise(e["text"])) for e in examples])


def main():
    examples = json.loads((ROOT / "training" / "crisis_examples.json").read_text(encoding="utf-8"))["examples"]
    random.Random(7).shuffle(examples)
    cut = len(examples) // 5
    held_out, rest = examples[:cut], examples[cut:]
    model = WordModel(pack(*train(*prepare(rest)), threshold=0.5))
    found, danger = scores(model, held_out), np.array(["SAFE" not in e["ok"] for e in held_out])
    threshold = round(float(np.quantile(found[~danger], 1 - FALSE_ALARMS)), 3)
    print(f"{len(examples)} examples. On {cut} held-out ones, with threshold {threshold}: "
          f"catches {np.mean(found[danger] >= threshold):.0%} of the dangerous, flags {np.mean(found[~danger] >= threshold):.1%} of the harmless.")

    data = pack(*train(*prepare(examples)), threshold=threshold)
    text = json.dumps(data, indent=1) + "\n"
    for path in (ROOT / "services" / "shared" / "crisis_words.json", ROOT / "frontend" / "src" / "crisis-words.json"):
        path.write_text(text, encoding="utf-8", newline="\n")
    print(f"Saved the model ({len(text) // 1024} KB).")


if __name__ == "__main__":
    main()
