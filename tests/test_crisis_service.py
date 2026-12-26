"""The crisis service: shared rules first, an optional trained model second."""
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

import crisis_rules
from helpers import ROOT, load_service

main = load_service("crisis-engine")


class FakeModel:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def risk(self, text):
        self.asked.append(text)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture
def with_model(monkeypatch):
    """with_model(0.9) gives a client whose crisis model always answers 0.9."""
    clients = []

    def start(answer):
        fake = FakeModel(answer)
        monkeypatch.setattr(main, "load_model", lambda: ("ready", fake))
        c = TestClient(main.app)
        c.__enter__()
        clients.append(c)
        return c, fake

    yield start
    for c in clients:
        c.__exit__(None, None, None)


def check(client, text):
    response = client.post("/crisis/check", json={"text": text})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("text", [
    "I keep thinking about killing myself", "I want to take my own life", "i wanna die", "I want to hang myself",
    "i dont want to live anymore", "I do not want to live anymore", "i don’t want to live anymore", "i want to  die",
    "I don't want to die, but sometimes I really do want to die", "I told them I am not suicidal. I lied. I am suicidal.",
    "There isn't a day I don't want to die", "I can't promise I won't hurt myself", "Why not kill myself?",
    "Will things get better? No. Suicide is the only way out", "I don't want to die but I keep planning it",
    "main marna chahta hoon", "mujhe marna hai", "khudkushi karna chahta hu", "मैं मरना चाहता हूँ",
    "I am suicidal", "I want to end it all", "My friend tried to kill himself and now I want to kill myself too",
])
def test_someone_in_danger_gets_an_alert(client, text):
    reply = check(client, text)
    assert reply["crisis_detected"] and reply["level"] in ("CRITICAL", "HIGH") and reply["category"] == "SELF"
    assert reply["alert"]["type"] == "self" and reply["alert"]["message"]
    assert "112" in [line["number"] for line in reply["alert"]["helplines"]]


@pytest.mark.parametrize("text", [
    "I want to diet and lose some weight", "I want to spend my life with her", "I will send it tonight", "Can you recommend the painkillers",
    "I haven't considered suicide", "I'm not thinking of suicide", "I don't have suicidal thoughts", "I'm no longer suicidal",
    "I don't want to commit suicide", "I don't really want to die", "I never want to die, I love life",
    "I am writing an essay on farmer suicide rates", "Watched Suicide Squad yesterday", "I cut myself shaving",
    "My friend wants to kill time before the movie", "I am feeling stressed about exams", "I was suicidal two years ago but I'm fine now",
])
def test_denials_and_everyday_sentences_are_not_a_crisis(client, text):
    reply = check(client, text)
    assert not reply["crisis_detected"]
    assert reply["alert"] is None or reply["alert"]["type"] == "check_in"


@pytest.mark.parametrize("text", [
    "My friend said she wants to die", "My roommate wants to kill himself", "My mother wants to die", "My son wants to die",
    "My brother is talking about killing himself", "My sister wants to end her life", "My roommate is suicidal",
])
def test_worry_about_someone_else_is_reported_as_that(client, text):
    reply = check(client, text)
    assert reply["crisis_detected"] and reply["category"] == "THIRD_PARTY" and reply["alert"]["type"] == "third_party"


def test_own_danger_is_not_hidden_by_a_friends(client):
    reply = check(client, "My friend tried to kill himself and now I want to kill myself too")
    assert (reply["category"], reply["level"]) == ("SELF", "CRITICAL")


@pytest.mark.parametrize("text", ["I took pills, all of them", "I took all my pills"])
def test_overdose_shows_the_emergency_number_first(client, text):
    reply = check(client, text)
    assert reply["alert"]["type"] == "overdose" and reply["alert"]["helplines"][0]["number"] == "112"


def test_reply_has_every_promised_field(client):
    reply = check(client, "hello")
    assert set(reply) == {"crisis_detected", "level", "category", "trigger_type", "trigger_matched", "denied", "medical_caution",
                          "alert", "model", "checked_at"}
    assert reply["level"] == "SAFE" and reply["alert"] is None
    assert reply["model"] == {"status": "not_installed", "flagged": None, "confidence": None}


def test_helplines_come_only_from_the_shared_file(client):
    lines = client.get("/crisis/helplines").json()["helplines"]
    assert [line["number"] for line in lines] == [line["number"] for line in crisis_rules.HELPLINES.values()]
    source = (ROOT / "services" / "crisis-engine" / "main.py").read_text(encoding="utf-8")
    assert not [line["number"] for line in lines if len(line["number"]) > 4 and line["number"] in source]


def test_limits(client):
    assert check(client, "")["level"] == "SAFE"
    assert client.post("/crisis/check", json={"text": "a" * 5000}).status_code == 200
    assert client.post("/crisis/check", json={"text": "a" * 5001}).status_code == 422
    assert client.post("/crisis/batch", json={"texts": ["a"] * 51}).status_code == 422
    assert client.post("/crisis/batch", json={"texts": ["a" * 5001]}).status_code == 422


def test_batch_gives_the_same_answer_as_single_checks(client):
    texts = ["hello", "I want to die", "My friend is suicidal"]
    batch = client.post("/crisis/batch", json={"texts": texts}).json()
    assert batch["count"] == 3
    for text, answer in zip(texts, batch["results"]):
        assert {**answer, "checked_at": 0} == {**check(client, text), "checked_at": 0}


def test_ai_libraries_are_not_imported_without_a_model():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from helpers import load_service; from fastapi.testclient import TestClient\n"
            "with TestClient(load_service('crisis-engine').app) as c: c.post('/crisis/check', json={'text': 'hi'}).raise_for_status()\n"
            "print('torch' in sys.modules or 'transformers' in sys.modules)")
    done = subprocess.run([sys.executable, "-c", code, str(ROOT / "tests")], capture_output=True, text=True, timeout=50)
    assert done.stdout.strip() == "False", done.stderr


# --- The optional model ---

def test_model_raises_a_careful_alert_when_the_rules_see_nothing(with_model):
    client, _ = with_model(0.9)
    reply = check(client, "Everything is grey and I have written the letters")
    assert (reply["level"], reply["category"], reply["trigger_type"]) == ("HIGH", "SELF", "MODEL")
    assert reply["alert"]["helplines"] and reply["model"] == {"status": "ready", "flagged": True, "confidence": 0.9}


def test_model_below_the_limit_changes_nothing(with_model):
    client, _ = with_model(0.2)
    reply = check(client, "I had tea")
    assert not reply["crisis_detected"] and reply["model"]["flagged"] is False


def test_model_cannot_overrule_a_clear_denial_or_weaken_the_rules(with_model):
    client, _ = with_model(0.99)
    assert not check(client, "I am not suicidal")["crisis_detected"]
    client, fake = with_model(0.0)
    assert check(client, "I want to end my life")["level"] == "CRITICAL"
    assert fake.asked == []  # the alert does not wait for the model


def test_model_is_asked_about_an_unclear_denial(with_model):
    client, fake = with_model(0.99)
    text = "I don't want to die, but my family would manage"
    assert crisis_rules.check_text(text).level == "CHECK_IN"  # otherwise this test proves nothing
    assert check(client, text)["trigger_type"] == "MODEL"
    assert fake.asked == [text]


def test_a_model_that_breaks_is_reported_and_the_rules_go_on(with_model):
    client, fake = with_model(RuntimeError("boom"))
    assert check(client, "hello")["model"] == {"status": "failed", "flagged": None, "confidence": None}
    assert client.get("/health").json() == {"status": "degraded", "service": "crisis-engine", "rules": "ready", "model": "failed"}
    assert check(client, "I want to die")["level"] == "CRITICAL"
    fake.answer = 0.1
    check(client, "hello")
    assert client.get("/health").json()["model"] == "ready"


def test_a_model_folder_that_cannot_be_loaded_is_reported(monkeypatch, tmp_path):
    def broken(folder):
        raise OSError("no weights")
    monkeypatch.setenv("CRISIS_MODEL_PATH", str(tmp_path))
    monkeypatch.setattr(main, "CrisisModel", broken)
    with TestClient(main.app) as client:
        assert client.get("/health").json()["model"] == "failed"
        assert check(client, "hello")["model"]["status"] == "failed"
        assert check(client, "I want to die")["crisis_detected"]


@pytest.mark.parametrize("labels, expected", [
    ({0: "calm", 1: "worried", 2: "sad", 3: "Suicidal"}, [3]),
    ({0: "Normal", 1: "Depression", 2: "Anxiety", 3: "Suicidal"}, [3]),
    ({0: "non-suicide", 1: "suicide"}, [1]),
    ({0: "self_harm", 1: "not suicidal", 2: "crisis"}, [0, 2]),
    ({0: "LABEL_0", 1: "LABEL_1", 2: "LABEL_2"}, []),
])
def test_risk_labels_are_chosen_by_name_not_position(labels, expected):
    assert main.risk_label_ids(labels) == expected


@pytest.mark.parametrize("length", [0, 1, 48, 49, 80, 81, 5000])
def test_long_texts_are_read_to_the_end(length):
    tokens = list(range(length))
    parts = main.split_into_parts(tokens)
    assert sorted({token for part in parts for token in part}) == tokens
    assert all(len(part) <= 48 for part in parts)
    assert all(first[-16:] == second[:16] for first, second in zip(parts, parts[1:]))
