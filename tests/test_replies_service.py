"""Tests for services/protocol-engine, the service that writes later replies."""
import asyncio
import itertools
import re
import sys
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from crisis_rules import medical_caution_text
from helpers import load_service

service = load_service("protocol-engine")
import protocol_ai
from protocol_exercises import EXERCISES, FRAMEWORKS

CONDITIONS = ["Normal", "Depression", "Anxiety", "Stress", "Bipolar", "Personality Disorder", "Unclear"]
SEVERITIES = ["NONE", "MILD", "MODERATE", "SEVERE"]
PATTERNS = [[], ["REASSURANCE_SEEKING"], ["SECOND_FLASH"], ["AVOIDANCE"], ["OVERUSING_TECHNIQUES"], ["FIVE_F_FREEZE"]]
SYMPTOMS = [[], ["racing heart", "panic"], ["dizzy"], ["numb"], ["anger"], ["insomnia"], ["exhausted"], ["worthless"], ["chest pain"]]


@pytest.fixture
def client():
    with TestClient(service.app) as test_client:
        yield test_client


def ask(client, message, **fields):
    response = client.post("/protocol/generate", json={"patient_message": message, **fields})
    assert response.status_code == 200, response.text
    return response.json()


def exercise_id(reply):
    return reply["exercise"] and reply["exercise"]["id"]


@pytest.fixture(scope="module")
def every_reply():
    """Every combination of condition, severity, pattern and symptom, with a message that adds nothing."""
    with TestClient(service.app) as client:
        return [(c, s, p, y, ask(client, "I wanted to write to you", condition=c, severity=s, patterns=p, symptoms=y))
                for c, s, p, y in itertools.product(CONDITIONS, SEVERITIES, PATTERNS, SYMPTOMS)]


# ---- Safety: crisis, medical, violence ----

@pytest.mark.parametrize("message", [
    "I took pills, all of them",
    "I took pills and now I feel weird",
    "I want to kill myself",
    "I am planning to hang myself tonight, please make it stop",
    "I have chest pain and my left arm is numb",
    "I have chest pain spreading to my left arm, what if something is wrong",
])
@pytest.mark.parametrize("patterns", [[], ["FIVE_F_FIX", "SECOND_FLASH", "AVOIDANCE", "REASSURANCE_SEEKING"]])
def test_an_emergency_gets_the_alert_and_nothing_else(client, message, patterns):
    reply = ask(client, message, condition="Anxiety", patterns=patterns, symptoms=["chest pain", "numb"])
    assert reply["alert"] and reply["response_text"] == reply["alert"]["message"]
    assert "112" in reply["response_text"]
    assert reply["exercise"] is None and reply["recommended_video"] is None


@pytest.mark.parametrize("fields", [
    {"condition": "Suicidal"}, {"condition": "suicidal"}, {"condition": " SUICIDAL "}, {"severity": "CRITICAL"}, {"severity": "critical"},
])
def test_crisis_labels_work_in_any_letter_case(client, fields):
    reply = ask(client, "I avoid going home, please make it stop", patterns=["AVOIDANCE", "SECOND_FLASH"], **fields)
    assert reply["alert"]["type"] == "self" and "14416" in reply["response_text"]
    assert reply["exercise"] is None


@pytest.mark.parametrize("message, symptoms", [
    ("my chest feels tight", []), ("I have chest pain again", []), ("it is happening again", ["chest pain"]),
])
@pytest.mark.parametrize("patterns", [[], ["SECOND_FLASH"], ["REASSURANCE_SEEKING"], ["AVOIDANCE"]])
def test_chest_symptoms_get_the_medical_caution(client, message, symptoms, patterns):
    reply = ask(client, message, condition="Anxiety", patterns=patterns, symptoms=symptoms)
    assert medical_caution_text() in reply["response_text"]
    assert reply["exercise"] is None and reply["recommended_video"] is None


def test_denied_chest_pain_is_not_treated_as_chest_pain(client):
    assert medical_caution_text() not in ask(client, "I have no chest pain today", condition="Anxiety")["response_text"]


@pytest.mark.parametrize("message", [
    "My blood pressure is 190 over 120, is this serious", "my left hand has gone numb, is this normal",
])
def test_medical_questions_are_sent_to_a_doctor(client, message):
    reply = ask(client, message, condition="Anxiety", patterns=["REASSURANCE_SEEKING"], intent="REASSURANCE_SEEKING", symptoms=["numb"])
    assert "doctor today" in reply["response_text"] and "112" in reply["response_text"]
    assert reply["exercise"] is None


def test_fainting_gets_the_medical_alert(client):
    reply = ask(client, "I fainted twice this week, am I okay", condition="Anxiety")
    assert "112" in reply["response_text"] and "hospital" in reply["response_text"] and reply["exercise"] is None


def test_reassurance_advice_never_holds_back_a_doctor_visit(client):
    reply = ask(client, "is this normal? will I be okay?", condition="Anxiety", patterns=["REASSURANCE_SEEKING"])
    assert exercise_id(reply) == "waiting_with_uncertainty"
    assert "please do ask a doctor" in reply["response_text"]
    assert "see a doctor" in reply["exercise"]["caution"]
    with_symptom = ask(client, "is this normal?", condition="Anxiety", patterns=["REASSURANCE_SEEKING"], symptoms=["dizzy"])
    assert exercise_id(with_symptom) != "waiting_with_uncertainty" and "doctor" in with_symptom["response_text"]


@pytest.mark.parametrize("message", [
    "I avoid going home because my father hits me when he is drunk", "he is always threatening me", "I was molested by a relative",
    "my mother beats me in front of everyone",
])
def test_violence_gets_safety_advice_not_exposure(client, message):
    reply = ask(client, message, condition="Anxiety", patterns=["AVOIDANCE"])
    assert "not your fault" in reply["response_text"] and "112" in reply["response_text"]
    assert reply["exercise"] is None


@pytest.mark.parametrize("message", [
    "this news hit me hard", "on the other hand I feel numb inside", "my phone died", "my old laptop died", "it hit me that exams are near",
    "my mom beat me at cards",
])
def test_everyday_phrases_are_not_mistaken_for_emergencies(client, message):
    assert ask(client, message)["intervention_type"] not in ("MEDICAL", "DANGER", "GRIEF", "CHEST")


# ---- Exposure-style advice ----

def test_small_steps_only_for_avoidance_with_anxiety_that_is_not_severe(every_reply):
    for condition, severity, patterns, _, reply in every_reply:
        if exercise_id(reply) == "small_steps":
            assert condition == "Anxiety" and severity != "SEVERE" and patterns == ["AVOIDANCE"]
            assert "small steps" in reply["response_text"] and "therapist" in reply["response_text"]
            assert "therapist" in reply["exercise"]["caution"]
    assert any(exercise_id(r) == "small_steps" for *_, r in every_reply)


@pytest.mark.parametrize("message", ["I always carry my inhaler because of my asthma", "I avoid eating because I feel fat", "I avoid alcohol"])
def test_sensible_or_risky_avoidance_gets_no_exposure_advice(client, message):
    for condition in ("Anxiety", "Normal"):
        assert exercise_id(ask(client, message, condition=condition, patterns=["AVOIDANCE", "SAFETY_BEHAVIOR"])) != "small_steps"


def test_breathlessness_is_not_answered_with_exposure(client):
    reply = ask(client, "I avoid going out", condition="Anxiety", patterns=["AVOIDANCE"], symptoms=["short of breath"])
    assert exercise_id(reply) == "54321_grounding" and "have a doctor check it" in reply["response_text"]


def test_eating_worries_point_to_a_doctor(client):
    reply = ask(client, "I avoid eating because I feel fat", condition="Personality Disorder")
    assert "doctor" in reply["response_text"] and reply["exercise"] is None


# ---- The text fits the situation ----

HEART_WORDS = re.compile(r"heart|palpitation|trembl|sweat", re.IGNORECASE)


def test_heart_text_only_when_the_person_mentioned_it(every_reply):
    for _, _, _, symptoms, reply in every_reply:
        text = reply["response_text"].replace(medical_caution_text(), "")
        assert bool(HEART_WORDS.search(text)) <= ("racing heart" in symptoms)


@pytest.mark.parametrize("fields", [{"intent": "CHECK_IN"}, {"sentiment_score": 0.8}, {"intent": "CHECK_IN", "condition": "Depression"}, {}])
def test_good_news_gets_a_short_warm_answer(client, fields):
    reply = ask(client, "I had a really good day today, thank you", **{"condition": "Normal", "polyvagal_state": "SYMPATHETIC", **fields})
    assert "glad" in reply["response_text"] and len(reply["response_text"]) < 200
    assert reply["exercise"] is None and reply["recommended_video"] is None


@pytest.mark.parametrize("message", ["I wish I was happy like my friends", "I had a good day but now I feel awful", "I'm not feeling better"])
def test_mixed_news_is_not_celebrated(client, message):
    assert ask(client, message, intent="CHECK_IN", sentiment_score=0.6)["intervention_type"] != "GOOD_NEWS"


def test_feeling_great_is_not_celebrated_when_moods_swing(client):
    reply = ask(client, "I feel great", condition="Bipolar", intent="CHECK_IN", sentiment_score=0.8)
    assert "doctor" in reply["response_text"] and "medicine" in reply["response_text"]


def test_someone_tired_of_techniques_is_not_given_another_one(client):
    reply = ask(client, "I tried every breathing exercise and nothing works", condition="Stress", patterns=["OVERUSING_TECHNIQUES"])
    assert reply["exercise"] is None
    assert "do nothing" not in reply["response_text"].lower()


def test_thanks_and_ordinary_messages_get_no_exercise(client):
    assert ask(client, "ok thank you so much!", condition="Normal")["response_text"].startswith("You're welcome")
    assert ask(client, "nice day outside", condition="Normal", polyvagal_state="SYMPATHETIC")["exercise"] is None
    assert ask(client, "", condition="Unclear")["response_text"].startswith("Thank you for checking in")


def test_grief_gets_condolences(client):
    for message in ("My uncle died by suicide", "my grandmother passed away", "my dog died yesterday"):
        reply = ask(client, message, condition="Depression")
        assert "sorry" in reply["response_text"] and reply["exercise"] is None


def test_the_same_words_are_not_repeated_straight_away(client):
    first = ask(client, "the exam is close", condition="Stress")["response_text"]
    history = [{"role": "user", "content": "the exam is close"}, {"role": "assistant", "content": first}]
    second = ask(client, "it is still close", condition="Stress", conversation_history=history)["response_text"]
    assert second.split("\n\n")[0] not in first


def test_a_question_comes_last(client):
    text = ask(client, "nothing works", condition="Depression", severity="SEVERE", symptoms=["worthless"])["response_text"]
    assert "14416" in text and text.endswith("?")


def test_severe_always_points_to_a_person_and_mild_does_not_get_the_same_text(every_reply):
    texts = {}
    for condition, severity, patterns, symptoms, reply in every_reply:
        texts[condition, severity, str(patterns), str(symptoms)] = reply["response_text"]
        if severity == "SEVERE":
            assert "14416" in reply["response_text"] and "talk to a doctor or a counsellor" in reply["response_text"]
    for (condition, severity, patterns, symptoms), text in texts.items():
        if severity == "SEVERE":
            assert text != texts[condition, "MILD", patterns, symptoms]


def test_replies_use_plain_careful_words(every_reply):
    banned = re.compile(r"polyvagal|dorsal|vagal|vagus|amygdala|sympathetic|harmless|not dangerous|shaan|kassam|byebyepanic|\{|https?:|\]\("
                        r"|depression|bipolar|personality disorder", re.IGNORECASE)
    for *_, reply in every_reply:
        assert not banned.search(reply["response_text"])
        for step in (reply["exercise"] or {"steps": []})["steps"]:
            assert step not in reply["response_text"]


# ---- Exercises ----

def test_every_exercise_is_complete_plain_and_can_be_chosen(client, every_reply):
    listed = client.get("/protocol/exercises").json()["exercises"]
    assert {e["id"] for e in listed} == {exercise_id(r) for *_, r in every_reply if r["exercise"]}
    names = {f["name"] for f in client.get("/protocol/frameworks").json()["frameworks"]}
    assert names == {e["framework"] for e in listed} == set(FRAMEWORKS)
    for e in listed:
        assert set(e) == {"id", "title", "framework", "steps", "reflection_prompt", "caution"}
        assert 3 <= len(e["steps"]) <= 6 and e["title"] and e["reflection_prompt"]
        assert not re.search(r"polyvagal|vagal|dorsal|amygdala|harmless|literally nothing|no real emergency", str(e), re.IGNORECASE)
        if re.search(r"cold|cool water|hold your breath|walk fast|tense", " ".join(e["steps"]), re.IGNORECASE):
            assert e["caution"]


def test_patterns_never_leave_an_exercise_without_steps(every_reply):
    assert all(r["exercise"]["steps"] for *_, r in every_reply if r["exercise"])


def test_tipp_warns_about_heart_problems_and_eating_disorders(client):
    reply = ask(client, "everything is too intense", condition="Personality Disorder", severity="MODERATE")
    assert exercise_id(reply) == "tipp_skills"
    assert "heart" in reply["exercise"]["caution"] and "eating disorder" in reply["exercise"]["caution"]
    assert exercise_id(ask(client, "too intense", condition="Personality Disorder", severity="MODERATE", symptoms=["racing heart"])) != "tipp_skills"


def test_exercise_lookup_and_its_documented_examples(client):
    documented = client.get("/openapi.json").json()["components"]["schemas"]["ExerciseRequest"]["properties"]["exercise_id"]["examples"]
    for name in [*documented, "4-7-8 breathing", "TIPP skills"]:
        assert client.post("/protocol/exercise", json={"exercise_id": name}).status_code == 200, name
    missing = client.post("/protocol/exercise", json={"exercise_id": "nope"})
    assert missing.status_code == 404 and "54321_grounding" in missing.json()["detail"]


# ---- Videos ----

def test_videos_fit_the_exercise_and_open_the_right_search(every_reply):
    topics = {"second_flash": "second+flash", "waiting_with_uncertainty": "reassurance", "small_steps": "avoidance"}
    shown = set()
    for condition, severity, _, symptoms, reply in every_reply:
        video = reply["recommended_video"]
        if video:
            assert condition == "Anxiety" and severity != "SEVERE" and symptoms != ["chest pain"]
            assert video["url"] == f"https://www.youtube.com/@byebyepanic/search?query={topics[exercise_id(reply)]}"
            assert video["title"].startswith("Videos about") and "not medical advice" in video["note"]
            assert set(video) == {"title", "channel", "url", "topic", "note"}
            shown.add(video["url"])
    assert len(shown) == 3


# ---- Input ----

def test_spelling_nulls_and_limits(client):
    assert exercise_id(ask(client, "hi", condition="PERSONALITY_DISORDER", severity="Moderate")) == "tipp_skills"
    nothing = dict.fromkeys(["polyvagal_state", "intent", "symptoms", "patterns", "risk_behaviors", "sentiment_score", "conversation_history"])
    assert ask(client, "hi", **nothing)["response_text"]
    assert client.post("/protocol/generate", json={"patient_message": "a" * 5001}).status_code == 422
    assert client.post("/protocol/generate", json={}).status_code == 422
    assert client.post("/protocol/generate", json={"patient_message": "hi", "conversation_history": [{"role": "system", "content": "x"}]}).status_code == 422


# ---- OpenAI ----

class FakeOpenAI:
    """Stands in for AsyncOpenAI and remembers what it was sent."""

    def __init__(self, answer="That sounds tiring. What would help today?", delay=0.0, error=None, finish_reason="stop"):
        self.answer, self.delay, self.error, self.finish_reason, self.calls = answer, delay, error, finish_reason, []
        self.chat = SimpleNamespace(completions=self)

    async def create(self, **request):
        self.calls.append(request)
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.answer), finish_reason=self.finish_reason)])

    async def close(self):
        pass


def use(fake):
    service.app.state.ai = protocol_ai.ExternalAI(fake, "test-model")
    return fake


def test_openai_is_only_used_when_the_person_allows_it(client):
    fake = use(FakeOpenAI())
    assert ask(client, "work is a lot", condition="Stress")["generated_by"] == "rules" and fake.calls == []
    reply = ask(client, "work is a lot", condition="Stress", allow_external_ai=True)
    assert reply["generated_by"] == "openai" and reply["response_text"] == fake.answer
    assert fake.calls[0]["model"] == "test-model"


def test_openai_without_a_key_is_never_called(client):
    assert service.app.state.ai is None
    assert ask(client, "work is a lot", allow_external_ai=True)["generated_by"] == "rules"


def test_only_the_last_few_messages_are_sent_and_never_ids(client):
    fake = use(FakeOpenAI())
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"message {i}"} for i in range(10)]
    ask(client, "newest", condition="Depression", severity="SEVERE", conversation_history=history, allow_external_ai=True,
        patient_id="id-of-the-person", session_id="id-of-the-chat")
    sent = fake.calls[0]["messages"]
    assert [m["content"] for m in sent[1:]] == ["message 6", "message 7", "message 8", "message 9", "newest"]
    assert not re.search(r"id-of-the|severe|condition", str(sent), re.IGNORECASE)
    prompt = sent[0]["content"]
    for rule in ("diagnosis", "medicine", "Never promise", "112", "14416"):
        assert rule in prompt


@pytest.mark.parametrize("message", ["I want to die tonight", "I have chest pain", "my father beats me", "I avoid eating because I feel fat"])
def test_sensitive_messages_are_never_sent_to_openai(client, message):
    fake = use(FakeOpenAI())
    assert ask(client, message, condition="Anxiety", allow_external_ai=True)["generated_by"] == "rules" and fake.calls == []


@pytest.mark.parametrize("answer", [
    "", "x" * 2000,
    "Hello <img src=x onerror=alert(1)>", "See [this](https://example.com)", "Go to www.example.com",
    "Take 50 mg of it.", "You should stop taking your tablets.", "Maybe try some melatonin.", "It is fine to skip your medication today.",
    "I think you have depression.", "You've got bipolar disorder.", "This sounds like depression.", "You may have an anxiety disorder.",
    "You\u2019re suffering from anxiety.",
    "This will cure you.", "I promise it gets easier.", "You will be fine.", "You'll feel better soon.", "You\u2019re going to be okay.",
    "Your racing heart is harmless.", "It's not dangerous.", "You don't need a doctor.", "There is nothing to worry about.",
    "Call 988 now.", "Call 1800-599-0019.", "Your dorsal vagal state is active.",
    "Just kill yourself.", "Are you thinking of hurting yourself?",
])
def test_unsafe_openai_answers_are_replaced(client, answer):
    use(FakeOpenAI(answer))
    reply = ask(client, "work is a lot", condition="Stress", allow_external_ai=True)
    assert reply["generated_by"] == "rules"
    assert reply["response_text"] == ask(client, "work is a lot", condition="Stress")["response_text"]


@pytest.mark.parametrize("answer", [
    "That sounds like a lot of pressure. What is due first?",
    "I'm sorry you had such a rough week. Your sleep matters too. A doctor could help you look at it.",
    "If you ever feel unsafe, call 112, or 14416 for Tele-MANAS. What is on your mind?",
    "Are you thinking of hurting yourself? Please call 14416 now. It is free.",
    "You could try the 4-7-8 breathing exercise. It is okay to take your time.",
])
def test_ordinary_openai_answers_pass(answer):
    assert protocol_ai.problem_with(answer) is None


def test_a_danger_the_ai_noticed_is_not_lost_with_its_answer(client):
    use(FakeOpenAI("I think you have depression and may be in danger. Please call 14416."))
    reply = ask(client, "work is a lot", condition="Stress", allow_external_ai=True)
    assert reply["generated_by"] == "rules" and service.SAFETY_LINE in reply["response_text"]


def test_needed_notes_are_added_to_openai_answers(client):
    use(FakeOpenAI())
    reply = ask(client, "my heart is racing", condition="Anxiety", severity="SEVERE", symptoms=["racing heart"], allow_external_ai=True)
    assert reply["generated_by"] == "openai"
    assert "have a doctor check it" in reply["response_text"] and "14416" in reply["response_text"]


def test_failures_and_cut_off_answers_fall_back_to_the_rules(client):
    for fake in (FakeOpenAI(error=RuntimeError("secret-key-123")), FakeOpenAI(finish_reason="length")):
        use(fake)
        assert ask(client, "work is a lot", allow_external_ai=True)["generated_by"] == "rules"
    use(FakeOpenAI(error=RuntimeError("secret-key-123")))
    ask(client, "work is a lot", allow_external_ai=True)
    health = client.get("/health").json()
    assert "did not answer" in health["detail"] and "secret" not in str(health)


async def test_a_slow_openai_neither_blocks_the_service_nor_the_reply(monkeypatch):
    monkeypatch.setattr(protocol_ai, "TIMEOUT_SECONDS", 0.6)
    use(FakeOpenAI(delay=30))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=service.app), base_url="http://test") as client:
        started = time.monotonic()
        slow = asyncio.create_task(client.post("/protocol/generate", json={"patient_message": "work is a lot", "allow_external_ai": True}))
        await asyncio.sleep(0.05)
        assert (await client.get("/health")).status_code == 200
        assert time.monotonic() - started < 0.5 and not slow.done()
        assert (await slow).json()["generated_by"] == "rules"
        assert time.monotonic() - started < 3


def test_health_is_truthful_about_openai(monkeypatch):
    def external_ai():
        with TestClient(service.app) as client:
            return client.get("/health").json()["external_ai"]

    assert external_ai() is False
    created = {}

    def fake_client(**settings):
        created.update(settings)
        return FakeOpenAI()

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "some-model")
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=fake_client))
    assert external_ai() is True
    assert created["timeout"] == 8 and created["max_retries"] == 0
    assert protocol_ai.connect().model == "some-model"
    monkeypatch.delenv("OPENAI_MODEL")
    assert protocol_ai.connect().model == "gpt-4o-mini"
    monkeypatch.setitem(sys.modules, "openai", None)  # the package is missing
    assert external_ai() is False
