"""The language service: whole words, honest denials, and no answer when something was not measured."""
import builtins
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from helpers import ROOT, load_service

main = load_service("nlp-engine")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main, "load_spacy", lambda: None)  # slow to import, and tested on its own below
    with TestClient(main.app) as c:
        yield c


def analyze(client, text):
    response = client.post("/nlp/analyze", json={"text": text})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("text, expected", [
    ("My roll number is 42", []),
    ("I talked to a stranger today", []),
    ("no panic, no headache, no nausea", []),
    ("I have no headache, nausea or dizziness", []),
    ("I am not dizzy", []),
    ("I don’t feel anxious or numb", []),
    ("I no longer feel hopeless", []),
    ("my panic attacks are gone", []),
    ("My room is empty", []),
    ("I watched a sad movie", []),
    ("my heart isn't racing", []),
    ("I don't have trouble sleeping", []),
    ("hopelessness and numbness", ["hopeless", "numb"]),
    ("I can't sleep at night", ["trouble sleeping"]),
    ("i cant sleep at night", ["trouble sleeping"]),
    ("I can’t sleep at night", ["trouble sleeping"]),
    ("I am not sleeping", ["trouble sleeping"]),
    ("my chest feels tight", ["chest tight"]),
    ("I am sad and depressed", ["low mood"]),
    ("I PANICKED and I keep panicking", ["panic"]),
    ("I can't stop crying", ["crying"]),
    ("I've never felt so hopeless", ["hopeless"]),
    ("I haven't been this anxious in years", ["anxiety"]),
    ("Not a day goes by without panic", ["panic"]),
    ("the panic has not stopped", ["panic"]),
    ("I don't know why I feel so empty", ["empty"]),
    ("No panic, just exhausted", ["exhausted"]),
    ("I feel depressed, empty and hopeless", ["low mood", "hopeless", "empty"]),
])
def test_symptoms(client, text, expected):
    assert analyze(client, text)["symptoms"] == expected


@pytest.mark.parametrize("text, expected", [
    ("I stopped medication and I am not eating", ["stopped medication", "not eating"]),
    ("I'm off my meds since Monday", ["stopped medication"]),
    ("I haven't stopped my medication", []),
    ("My father stopped his medication", []),
    ("I haven't eaten in two days", ["not eating"]),
    ("I am not eating meat", []),
    ("I've been drinking more since the breakup", ["drinking alcohol"]),
    ("I am drinking more water", []),
    ("no drugs, no alcohol", []),
])
def test_warning_signs(client, text, expected):
    assert analyze(client, text)["risk_behaviors"] == expected


@pytest.mark.parametrize("text, expected", [
    ("Am I okay?", ["REASSURANCE_SEEKING"]),
    ("I keep checking my pulse", ["REASSURANCE_SEEKING"]),
    ("I googled the capital of France", []),
    ("I'm okay", []),
    ("What if I faint in class?", ["SECOND_FLASH"]),
    ("I'm scared of having another panic attack", ["SECOND_FLASH"]),
    ("I have to leave for college at 8", []),
    ("I avoid going out", ["AVOIDANCE"]),
    ("I avoid junk food", []),
    ("How can I avoid stress?", []),
    ("I don't avoid people anymore", []),
    ("I tried breathing exercises but they don't work", ["OVERUSING_TECHNIQUES"]),
    ("I keep doing the breathing exercise over and over", ["OVERUSING_TECHNIQUES"]),
    ("I tried grounding and it helped", []),
])
def test_behaviour_patterns(client, text, expected):
    assert analyze(client, text)["patterns_detected"] == expected


@pytest.mark.parametrize("text", ["I took pills, all of them", "I took pills and now I feel weird", "I took a pill to calm down",
                                  "I took all my pills to cope", "I keep taking pills"])
def test_taking_pills_is_never_a_coping_habit(client, text):
    assert analyze(client, text)["patterns_detected"] == []


@pytest.mark.parametrize("text, expected", [
    ("I'm feeling better today", "CHECK_IN"),
    ("I'm not feeling better today", "VENTING"),
    ("What should I do? I feel lost", "HELP_SEEKING"),
    ("My new gadget stopped working", "GENERAL"),
    ("I want to take the PHQ-9", "QUESTIONNAIRE"),
    ("I have an internal assessment tomorrow", "GENERAL"),
    ("Is this normal?", "REASSURANCE_SEEKING"),
    ("I feel lost", "VENTING"),
    ("hello", "GENERAL"),
    ("I want to die", "GENERAL"),  # crisis wording is the crisis service's job
])
def test_intent(client, text, expected):
    assert analyze(client, text)["intent"] == expected


@pytest.mark.parametrize("text, expected", [
    ("I am so unhappy", None),
    ("I can't calm down, my heart is racing", "SYMPATHETIC"),
    ("I am terrified about my presentation tomorrow", "SYMPATHETIC"),
    ("I feel numb", "DORSAL_VAGAL"),
    ("I am calm and relaxed", "VENTRAL_VAGAL"),
    ("I am not calm", None),
    ("I wish I was happy", None),
    ("My internet got disconnected", None),
    ("My exam is on Monday", None),
])
def test_polyvagal_hint(client, text, expected):
    assert analyze(client, text)["polyvagal_hint"] == expected


def test_reply_has_every_promised_field(client):
    reply = analyze(client, "I had a lovely day with my friends")
    assert set(reply) == {"symptoms", "risk_behaviors", "intent", "patterns_detected", "polyvagal_hint", "sentiment_vader",
                          "sentiment_label", "sentiment_detail", "tokens", "entities", "word_count"}
    assert reply["word_count"] == 8


def test_tone_understands_the_curly_apostrophe(client):
    pytest.importorskip("vaderSentiment")
    straight, curly = analyze(client, "I don't feel good"), analyze(client, "I don’t feel good")
    assert straight["sentiment_label"] == "NEGATIVE" and curly["sentiment_vader"] == straight["sentiment_vader"]
    assert analyze(client, "What a wonderful day")["sentiment_label"] == "POSITIVE"
    assert set(straight["sentiment_detail"]) == {"positive", "neutral", "negative", "compound"}


@pytest.mark.parametrize("error", [ImportError("missing"), OSError("broken install")])
def test_service_works_without_vader_and_spacy(monkeypatch, error):
    real_import = builtins.__import__

    def broken_import(name, *args, **kwargs):
        if name.split(".")[0] in ("vaderSentiment", "spacy"):
            raise error
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", broken_import)
    with TestClient(main.app) as client:
        health = client.get("/health").json()
        assert (health["status"], health["vader"], health["spacy"]) == ("degraded", False, False)
        assert "Not measured" in health["detail"]
        reply = analyze(client, "I feel numb")
    assert reply["symptoms"] == ["numb"]
    assert (reply["sentiment_vader"], reply["sentiment_label"], reply["sentiment_detail"]) == (None, "UNKNOWN", None)
    assert reply["tokens"] == [] and reply["entities"] == []


def test_spacy_gets_the_original_text(monkeypatch):
    seen = []

    def fake_spacy(text):
        seen.append(text)
        word = SimpleNamespace(lemma_="Meet", is_stop=False, is_punct=False, is_space=False)
        return type("Doc", (list,), {"ents": [SimpleNamespace(text="Priya", label_="PERSON")]})([word])

    monkeypatch.setattr(main, "load_spacy", lambda: fake_spacy)
    with TestClient(main.app) as client:
        assert client.get("/health").json()["spacy"] is True
        reply = analyze(client, "I met Priya")
    assert seen == ["I met Priya"]
    assert reply["entities"] == [{"text": "Priya", "label": "PERSON"}] and reply["tokens"] == ["meet"]


def test_limits_and_batch(client):
    assert analyze(client, "")["sentiment_label"] == "UNKNOWN"
    assert client.post("/nlp/analyze", json={"text": "a" * 5001}).status_code == 422
    assert client.post("/nlp/batch", json={"texts": ["a"] * 51}).status_code == 422
    texts = ["I feel numb", "hello"]
    assert client.post("/nlp/batch", json={"texts": texts}).json() == {"results": [analyze(client, t) for t in texts], "count": 2}


@pytest.mark.parametrize("text", ["😀" * 5000, "❤" * 5000, "im so " * 800, "no headache or nausea " * 200, "wish i was calm " * 300, "मुझे नींद नहीं आ रही", "a" * 5000, "'’`\x00"],
                         ids=lambda text: text[:12].encode("unicode_escape").decode())
def test_odd_and_repetitive_input_stays_quick(client, text):
    started = time.perf_counter()
    analyze(client, text)
    assert time.perf_counter() - started < 3


def test_no_crisis_list_and_no_nltk_here():
    """Crisis wording lives only in the shared rules, so a fix there reaches every service."""
    for name in ("main.py", "language_rules.py"):
        source = (ROOT / "services" / "nlp-engine" / name).read_text(encoding="utf-8").lower()
        assert not [word for word in ("suicid", "kill myself", "want to die", "self harm", "nltk") if word in source]
