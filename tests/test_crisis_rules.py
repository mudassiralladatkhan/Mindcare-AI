"""The shared crisis rules: every agreed example, and the promise that they never fail."""
import json
import re
import time

import pytest

import crisis_rules
from helpers import ROOT

CASES = json.loads((ROOT / "tests" / "crisis_cases.json").read_text(encoding="utf-8"))["cases"]
FIELDS = ("level", "category", "kind", "denied", "also_third_party", "medical_caution")


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["text"][:60])
def test_case(case):
    result = crisis_rules.check_text(case["text"])
    expected = {name: case[name] for name in FIELDS if name in case}
    assert expected, "a case must say what it expects"
    assert {name: getattr(result, name) for name in expected} == expected


@pytest.mark.parametrize("name", ["crisis_rules.json", "helplines.json"])
def test_browser_uses_the_same_file(name):
    page_copy = ROOT / "frontend" / "src" / name.replace("_", "-")
    assert page_copy.read_text(encoding="utf-8") == (ROOT / "services" / "shared" / name).read_text(encoding="utf-8")


def test_every_pattern_compiles_and_is_complete():
    names = [pattern["id"] for pattern in crisis_rules.RULES["patterns"]]
    assert len(names) == len(set(names)) > 0
    for pattern in crisis_rules.RULES["patterns"]:
        for key in ("regex", "unless_before", "unless_after", "requires"):
            if key in pattern:
                re.compile(crisis_rules._expand(pattern[key]), re.ASCII)
        assert pattern["level"] in {"CRITICAL", "HIGH", "CHECK_IN", "CAUTION"} and pattern["category"] and pattern["kind"]


def test_every_alert_has_a_message_and_helplines():
    alerts = [crisis_rules.build_alert(crisis_rules.check_text(case["text"])) for case in CASES]
    alerts += [crisis_rules.build_alert(crisis_rules.possible_risk(kind)) for kind in ("MODEL", "MOOD", "QUESTIONNAIRE")]
    shown = [alert for alert in alerts if alert]
    assert {alert["type"] for alert in shown} == {"self", "overdose", "third_party", "medical", "check_in"}
    for alert in shown:
        assert alert["message"].strip() and alert["trigger_type"]
        assert alert["title"].strip() or alert["level"] == "CHECK_IN"  # a check-in is a short note without a title
        assert alert["helplines"] and all(line["name"] and line["number"] and line["tel"] for line in alert["helplines"])
    assert crisis_rules.medical_caution_text().strip()


def test_every_result_the_rules_can_give_has_an_alert():
    """Also covers combinations that no example happens to use."""
    for pattern in crisis_rules.RULES["patterns"]:
        if pattern["level"] != "CAUTION":  # a caution is a sentence added to the reply, not an alert
            result = crisis_rules.CrisisResult(pattern["level"], pattern["category"], pattern["kind"], "x")
            assert crisis_rules.build_alert(result)["helplines"], pattern["id"]


def test_safe_messages_get_no_alert():
    assert crisis_rules.build_alert(crisis_rules.check_text("I had tea with my friend")) is None


@pytest.mark.parametrize("text", [None, "", "   ", "\n\n", "\x00", "😀" * 500, "a" * 50_000, "im so " * 9_000, "I want to die " * 4_000,
                                  "'’`", "\ud800", "मैं ठीक हूँ", "...!!!???"], ids=lambda text: repr(text)[:20])
def test_odd_input_never_raises(text):
    result = crisis_rules.check_text(text)
    crisis_rules.build_alert(result)
    assert result.level in {"CRITICAL", "HIGH", "CHECK_IN", "SAFE"}


def test_one_check_is_fast():
    text = ("I went to class and then I did not feel like talking to my friend about the exam. " * 70)[:5000]
    times = []
    for _ in range(20):  # the best of twenty, so that a busy computer does not fail the test
        started = time.perf_counter()
        crisis_rules.check_text(text)
        times.append(time.perf_counter() - started)
    assert min(times) < 0.150  # about 0.013 on a quiet computer; the limit only catches a rule that has become very slow


def test_the_word_model_only_ever_asks_a_careful_question(monkeypatch):
    monkeypatch.setattr(crisis_rules._WORD_MODEL, "threshold", 0.0)
    found = crisis_rules.check_text("some words the rules do not know")
    assert (found.level, found.kind, found.detected) == ("CHECK_IN", "WORDS", False)
    assert "check on you" in crisis_rules.build_alert(found)["message"]
    assert crisis_rules.check_text("I am not suicidal").level == "SAFE"


def test_browser_uses_the_same_word_model():
    assert (ROOT / "frontend/src/crisis-words.json").read_bytes() == (ROOT / "services/shared/crisis_words.json").read_bytes()


def test_every_rule_is_used_by_an_example():
    texts = [" " + crisis_rules.normalise(case["text"]) for case in CASES]
    unused = [p["id"] for p in crisis_rules._PATTERNS if not any(crisis_rules._find(p, text) for text in texts)]
    assert unused == [], "add an example to tests/crisis_cases.json for each of these"
