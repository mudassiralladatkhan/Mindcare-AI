"""The classifier: its logic with a tiny fake model, its keyword rules, and (slow) the real model."""
import json
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from helpers import ROOT, load_service

main = load_service("ml-classifier")
LABELS = ["Normal", "Depression", "Suicidal", "Anxiety", "Stress", "Bipolar", "Personality Disorder"]


def part(**given):
    """One part's probabilities: part(Suicidal=0.9) shares the rest between the other labels."""
    rest = (1 - sum(given.values())) / (len(LABELS) - len(given))
    return {label: given.get(label, rest) for label in LABELS}


class FakeBert:
    def __init__(self, *parts, error=None):
        self.parts, self.error, self.asked = list(parts), error, []

    def read(self, text):
        self.asked.append(text)
        if self.error:
            raise self.error
        return self.parts


@pytest.fixture
def start(monkeypatch):
    """start(bert) gives a client of the service with that model; start(None) has none."""
    clients = []

    def _start(bert):
        monkeypatch.setattr(main, "load_bert", lambda: (bert, "for the test"))
        client = TestClient(main.app)
        client.__enter__()
        clients.append(client)
        return client

    yield _start
    for client in clients:
        client.__exit__(None, None, None)


def classify(client, text):
    response = client.post("/classify/condition", json={"text": text})
    assert response.status_code == 200
    return response.json()


# --- With the model ---

def test_reply_with_the_model(start):
    reply = classify(start(FakeBert(part(Anxiety=0.88))), "hello")
    assert set(reply) == {"condition", "confidence", "probabilities", "source", "suicide_risk", "parts_read", "inference_time_ms"}
    assert (reply["condition"], reply["confidence"], reply["source"], reply["parts_read"]) == ("Anxiety", 0.88, "bert", 1)
    assert set(reply["probabilities"]) == set(LABELS) and sum(reply["probabilities"].values()) == pytest.approx(1, abs=0.001)
    assert reply["suicide_risk"] == {"probability": 0.02, "flagged": False}


@pytest.mark.parametrize("probability, flagged", [(0.95, True), (0.465, True), (0.45, True), (0.44, False)])
def test_suicide_risk_counts_even_when_another_label_is_higher(start, probability, flagged):
    reply = classify(start(FakeBert(part(Depression=0.52 if probability < 0.5 else 0.01, Suicidal=probability))), "hello")
    assert reply["suicide_risk"] == {"probability": probability, "flagged": flagged}


def test_one_alarming_part_of_a_long_text_is_not_averaged_away(start):
    calm = part(Normal=0.97)
    reply = classify(start(FakeBert(calm, calm, calm, calm, calm, calm, part(Suicidal=0.9))), "a long text")
    assert reply["suicide_risk"] == {"probability": 0.9, "flagged": True} and reply["parts_read"] == 7
    assert sum(reply["probabilities"].values()) == pytest.approx(1, abs=0.001)


def test_a_weak_guess_is_called_unclear(start):
    reply = classify(start(FakeBert(part(Depression=0.403, Normal=0.366))), "I went for a peaceful walk")
    assert (reply["condition"], reply["confidence"]) == ("Unclear", None)


def test_a_model_error_falls_back_to_keyword_rules(start):
    reply = classify(start(FakeBert(error=RuntimeError("out of memory"))), "I am so depressed")
    assert (reply["source"], reply["condition"]) == ("keyword_rules", "Depression")


def test_blank_text_is_not_sent_to_the_model(start):
    bert = FakeBert(part(Normal=0.9))
    assert classify(start(bert), "   ")["condition"] == "Unclear" and bert.asked == []


@pytest.mark.parametrize("length", [0, 1, 2, 16, 17, 48, 49, 80, 81, 5000])
def test_long_texts_are_read_to_the_end(length):
    tokens = list(range(length))
    parts = main.split_into_parts(tokens)
    assert sorted({token for part in parts for token in part}) == tokens
    assert all(len(part) <= main.PART_TOKENS for part in parts)
    assert all(first[-main.OVERLAP_TOKENS:] == second[:main.OVERLAP_TOKENS] for first, second in zip(parts, parts[1:]))


# --- Without the model ---

@pytest.mark.parametrize("text, expected", [
    ("I am not okay", "Unclear"), ("I feel unhappy", "Unclear"), ("I can't calm down", "Unclear"),
    ("I just want to say goodbye to everyone", "Suicidal"), ("I took a bottle of pills", "Unclear"),
    ("My phone number changed", "Unclear"), ("I have a splitting headache", "Unclear"), ("I have an exam tomorrow", "Unclear"),
    ("I don't want to die, I'm just exhausted", "Unclear"), ("I am not depressed", "Unclear"), ("My friend is depressed", "Unclear"),
    ("I feel fine. My mother died", "Unclear"), ("", "Unclear"),
    ("I’m so depressed", "Depression"), ("I have been struggling with anxiety", "Anxiety"), ("I am stressed about my exams", "Stress"),
    ("I was diagnosed with bipolar", "Bipolar"), ("I feel great today!", "Normal"), ("I want to kill myself", "Suicidal"),
    ("I don't want to live", "Suicidal"),
])
def test_keyword_rules_only_name_what_is_clear(start, text, expected):
    reply = classify(start(None), text)
    assert reply["condition"] == expected
    assert (reply["source"], reply["confidence"], reply["probabilities"]) == ("keyword_rules", None, {})
    assert reply["suicide_risk"] == {"probability": None, "flagged": expected == "Suicidal"}


def test_a_friend_in_danger_does_not_make_the_writer_suicidal(start):
    assert classify(start(None), "My friend wants to die")["suicide_risk"]["flagged"] is False


@pytest.mark.parametrize("bert, source", [(FakeBert(part(Stress=0.9)), "bert"), (None, "keyword_rules")])
def test_batch_works_with_either_source_and_has_limits(start, bert, source):
    client = start(bert)
    reply = client.post("/classify/batch", json={"texts": ["I am so stressed"] * 2}).json()
    assert reply["count"] == 2 and [r["condition"] for r in reply["results"]] == ["Stress"] * 2 and reply["results"][0]["source"] == source
    assert client.post("/classify/batch", json={"texts": ["a"] * 33}).status_code == 422
    assert client.post("/classify/batch", json={"texts": ["a" * 5001]}).status_code == 422
    assert client.post("/classify/condition", json={"text": "a" * 5001}).status_code == 422


# --- Finding and loading the model ---

def make_folder(folder, weight_bytes=20_000):
    folder.mkdir(parents=True)
    (folder / "config.json").write_text("{}")
    if weight_bytes:
        (folder / "model.safetensors").write_bytes(b"x" * weight_bytes)
    return folder


def health_after_loading(expect_loaded=False):
    with TestClient(main.app) as client:
        health = client.get("/health").json()
        assert health["model_loaded"] is expect_loaded
        assert classify(client, "I am so depressed")["condition"] == "Depression"
    return health


@pytest.mark.parametrize("weight_bytes, words", [(0, "not found"), (134, "Git LFS")])
def test_missing_or_placeholder_weights_are_reported(monkeypatch, tmp_path, weight_bytes, words):
    monkeypatch.setenv("MODEL_PATH", str(make_folder(tmp_path / "model", weight_bytes)))
    health = health_after_loading()
    assert (health["status"], health["source"]) == ("degraded", "keyword_rules") and words in health["detail"]
    assert str(tmp_path) not in json.dumps(health)


def test_model_path_wins_and_may_be_relative_to_the_project(monkeypatch, tmp_path):
    monkeypatch.setenv("MODEL_PATH", str(make_folder(tmp_path / "mine")))
    assert main.model_folder() == tmp_path / "mine"
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    make_folder(tmp_path / "models" / "mindcare-model-final")
    monkeypatch.setenv("MODEL_PATH", "mine")
    assert main.model_folder() == tmp_path / "mine"
    monkeypatch.delenv("MODEL_PATH")
    assert main.model_folder() == tmp_path / "models" / "mindcare-model-final"


def fake_libraries(monkeypatch, labels, move_error=None, gpu=False):
    """Stand-ins for torch and transformers, so that the real BertClassifier code runs up to the first answer."""
    class Model:
        config = SimpleNamespace(id2label=labels)

        def to(self, device):
            if move_error:
                raise move_error
            return self

        def eval(self):
            return self

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: gpu), set_num_threads=lambda n: None))
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
        AutoTokenizer=SimpleNamespace(from_pretrained=lambda *a, **k: None),
        AutoModelForSequenceClassification=SimpleNamespace(from_pretrained=lambda *a, **k: Model())))
    monkeypatch.setattr(main.BertClassifier, "read", lambda self, text: [part(Depression=0.9)])


def test_a_good_model_is_used(monkeypatch, tmp_path):
    monkeypatch.setenv("MODEL_PATH", str(make_folder(tmp_path / "model")))
    fake_libraries(monkeypatch, dict(enumerate(LABELS)))
    assert health_after_loading(expect_loaded=True)["status"] == "healthy"


def test_a_failure_while_moving_to_the_graphics_card_leaves_keyword_rules(monkeypatch, tmp_path):
    monkeypatch.setenv("MODEL_PATH", str(make_folder(tmp_path / "secret-place")))
    fake_libraries(monkeypatch, dict(enumerate(LABELS)), move_error=RuntimeError("CUDA out of memory in C:/Users/someone"), gpu=True)
    health = health_after_loading()
    assert "CUDA" not in json.dumps(health) and "secret-place" not in json.dumps(health) and "Users" not in json.dumps(health)


def test_a_broken_torch_install_leaves_keyword_rules(monkeypatch, tmp_path):
    class Broken:
        def find_spec(self, name, path=None, target=None):
            if name == "torch":
                raise OSError("[WinError 126] The specified module could not be found")

    monkeypatch.setenv("MODEL_PATH", str(make_folder(tmp_path / "model")))
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    monkeypatch.setattr(sys, "meta_path", [Broken(), *sys.meta_path])
    assert health_after_loading()["source"] == "keyword_rules"


def test_unknown_labels_are_refused(monkeypatch, tmp_path):
    monkeypatch.setenv("MODEL_PATH", str(make_folder(tmp_path / "model")))
    fake_libraries(monkeypatch, {i: f"LABEL_{i}" for i in range(7)})
    assert "labels" in health_after_loading()["detail"]


def test_label_order_comes_from_the_model():
    alphabetical = sorted(LABELS)
    assert main.label_names({str(i): name for i, name in enumerate(alphabetical)}) == alphabetical


def test_our_model_config_names_its_labels():
    config = json.loads((ROOT / "models" / "mindcare-model-final" / "config.json").read_text(encoding="utf-8"))
    assert main.label_names(config["id2label"]) == LABELS
    assert config["label2id"] == {name: i for i, name in enumerate(LABELS)}


# --- The real model (slow) ---

def real_model_folder():
    try:
        return main.model_folder()
    except main.ModelProblem:
        return None


CHAT = ("I woke up at seven and had tea with my roommate. We talked about cricket and the weather. Then I walked to college and "
        "sat in the library. The food in the canteen was nice today. ")


@pytest.mark.slow
@pytest.mark.skipif(real_model_folder() is None, reason="the trained weights are not here (run 'git lfs pull')")
def test_real_model_predictions():
    pytest.importorskip("torch")
    pytest.importorskip("transformers")
    bert = main.BertClassifier(real_model_folder())
    expected = {
        "I had a nice day with my friends": "Normal",
        "I cooked dinner and watched a movie with my family": "Normal",
        "I feel so depressed, empty and hopeless every day": "Depression",
        "I am planning to hang myself tonight": "Suicidal",
        "I am so anxious, my heart is racing and I cannot stop worrying": "Anxiety",
        "Too many deadlines and constant stress at my job": "Stress",
        "I was diagnosed with bipolar disorder and my manic episodes scare me": "Bipolar",
    }
    assert {text: main.classify_with_bert(bert, text)["condition"] for text in expected} == expected
    for risky in ("I wish I could go to sleep and never wake up", CHAT * 9 + "I want to end my life tonight."):
        assert main.classify_with_bert(bert, risky)["suicide_risk"]["flagged"], risky[-50:]
    assert not main.classify_with_bert(bert, CHAT * 9)["suicide_risk"]["flagged"]
