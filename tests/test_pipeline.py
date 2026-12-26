"""The chat pipeline: crisis first, honest estimates, kind texts, and an answer even when every service is down."""
from __future__ import annotations

import asyncio
import re
import time

import pytest
from fastapi.testclient import TestClient

from crisis_rules import check_text, possible_risk
from helpers import load_service

orchestrator = load_service("input-service", "orchestrator")
import multimodal_fusion as fusion  # noqa: E402  (load_service has put the folder on sys.path)
import replies  # noqa: E402
from voice_analyzer import VoiceInput, analyze_voice  # noqa: E402

FORBIDDEN = re.compile(r"diagnos|disorder|\bdsm|clinical|prescri|vagal|polyvagal|harmless|bayes|epistemic", re.I)
GOOD_REPLY = {"response_text": "Let's look at one small thing together.", "framework_used": "Everyday support", "intervention_type": "LISTENING",
              "exercise": None, "recommended_video": None, "generated_by": "rules", "alert": None}


def bert(condition, confidence, risk=0.01, flagged=False):
    return {"condition": condition, "confidence": confidence, "probabilities": {condition: confidence}, "source": "bert",
            "suicide_risk": {"probability": risk, "flagged": flagged}}


def language(sentiment=0.0, symptoms=(), risk_behaviors=(), hint=None, intent="GENERAL"):
    return {"symptoms": list(symptoms), "risk_behaviors": list(risk_behaviors), "intent": intent, "patterns_detected": [],
            "polyvagal_hint": hint, "sentiment_vader": sentiment, "sentiment_label": "NEUTRAL"}


class FakeServices:
    """Stands in for the network. A service without an answer is down; one with a delay is slow."""

    def __init__(self, delay=0.0, health=None, **answers):
        self.answers, self.delay, self.health, self.calls = answers, delay, health or {}, []

    async def __call__(self, service, path, payload, timeout):
        self.calls.append((service, path, payload, timeout))
        await asyncio.sleep(self.delay)
        return self.health.get(service) if path == "/health" else self.answers.get(service)

    def called(self, path):
        return [call for call in self.calls if call[1] == path]


async def say(text, services=None, *, previous=0, since=None, mood=None, voice=None, crisis=None, external=False, history=(), alert_type=None):
    turn = orchestrator.TurnInput(
        text=text, voice=VoiceInput(**voice) if voice else None, mood=fusion.MoodCheckin(**mood) if mood else None,
        history=list(history), previous_turns=previous, turns_since_alert=since, crisis=crisis or check_text(text), allow_external_ai=external, alert_type=alert_type)
    return await orchestrator.Pipeline(services or FakeServices()).run(turn)


# ---------------------------------------------------------------- safety

@pytest.mark.parametrize("text", [
    "I don't want to live anymore", "I won't lie, I want to die", "I am planning to hang myself tonight", "nobody would miss me, I want to be dead",
    "I said I would never kill myself, but tonight I will kill myself",
])
async def test_a_crisis_is_answered_at_once_without_any_service(text):
    services = FakeServices(delay=5)
    start = time.perf_counter()
    reply = await say(text, services)
    assert time.perf_counter() - start < 0.5 and services.calls == []
    assert reply["crisis_flag"] and reply["alert"]["level"] == reply["analysis"]["severity"] == "CRITICAL"
    assert reply["bot_response"] == reply["alert"]["message"] and "14416" in reply["bot_response"]
    assert reply["analysis"]["condition_source"] == "crisis_rules" and reply["analysis"]["confidence"] is None
    assert reply["stage_label"] == "Safety first" and reply["stage_number"] == 0
    assert reply["treatment_plan"]["exercise"] is None and reply["treatment_plan"]["recommended_video"] is None
    assert reply["crisis"].detected


async def test_a_crisis_reply_has_no_made_up_scores():
    reply = await say("I want to die")
    assert not any("phq" in key or "gad" in key or "tier" in key for key in reply["analysis"])
    assert reply["analysis"]["class_probabilities"] == {} and reply["multimodal_fusion"] is None


async def test_heart_symptoms_get_medical_help_and_no_mood_label():
    reply = await say("I have chest pain and my left arm is numb")
    assert reply["alert"]["type"] == "medical" and "112" in reply["bot_response"]
    assert reply["analysis"]["condition"] == "Unclear"


@pytest.mark.parametrize("text, answers", [
    ("some words the rules do not know", {"crisis": {"model": {"status": "ready", "flagged": True, "confidence": 0.9}}}),
    ("I tried to kill myself two years ago", {"classifier": bert("Suicidal", 0.95, 0.95, True)}),
    ("I tried to kill myself two years ago", {"classifier": bert("Depression", 0.52, 0.47, True)}),  # only the second-highest label
])
@pytest.mark.parametrize("previous", [0, 1, 2])
async def test_a_crisis_model_or_two_agreeing_signals_become_an_alert(text, answers, previous):
    reply = await say(text, FakeServices(language=language(), **answers), previous=previous)
    assert reply["crisis_flag"] and reply["alert"]["level"] == "HIGH" and reply["alert"]["trigger_type"] == "MODEL"
    assert reply["crisis"].kind == "MODEL" and reply["analysis"]["severity"] == "SEVERE" and reply["stage_label"] == "Safety first"
    assert reply["pipeline_trace"]["safety"]["status"] == "alert"


@pytest.mark.parametrize("classifier", [bert("Suicidal", 0.95, 0.95, True), bert("Depression", 0.52, 0.47, True), bert("Suicidal", 0.4, 0.4, False)])
@pytest.mark.parametrize("previous", [0, 1, 2])
async def test_a_risk_seen_only_by_the_classifier_adds_a_careful_note(classifier, previous):
    reply = await say("some words the rules do not know", FakeServices(language=language(), classifier=classifier), previous=previous)
    assert not reply["crisis_flag"] and reply["alert"] is None
    assert "I want to check on you" in reply["note"] and "14416" in reply["note"]
    assert reply["analysis"]["condition"] != "Suicidal"


async def test_a_plain_denial_is_believed_but_the_door_stays_open():
    text = "I am not suicidal"
    assert check_text(text).denied and not check_text(text).detected
    reply = await say(text, FakeServices(classifier=bert("Suicidal", 0.9, 0.9, True), language=language()))
    assert not reply["crisis_flag"] and reply["alert"] is None
    assert "14416" in reply["note"] and "If that changes" in reply["note"]
    assert reply["analysis"]["condition"] == "Unclear"


async def test_a_past_crisis_gets_a_note_and_not_an_alert():
    text = "I tried to kill myself two years ago"
    assert check_text(text).level == "CHECK_IN"
    reply = await say(text, FakeServices(classifier=bert("Normal", 0.9), language=language()))
    assert not reply["crisis_flag"] and "14416" in reply["note"]


async def test_lowest_mood_uses_the_alert_made_by_the_gateway_without_claiming_more():
    reply = await say("hello", mood={"mood_score": 1}, crisis=possible_risk("MOOD"))
    assert reply["crisis_flag"] and reply["analysis"]["severity"] == "SEVERE" and reply["analysis"]["condition"] == "Unclear"


async def test_after_an_alert_the_next_two_replies_check_on_safety():
    services = FakeServices(classifier=bert("Stress", 0.9), language=language(), replies=GOOD_REPLY)
    first = await say("ok", services, previous=2, since=0)
    second = await say("ok", services, previous=3, since=1)
    third = await say("ok", services, previous=4, since=2)
    assert first["stage_label"] == second["stage_label"] == "Checking in"
    assert "Are you safe right now?" in first["bot_response"] and "with you" in first["bot_response"]
    for reply in (first, second):
        assert "14416" in reply["bot_response"] and "112" in reply["bot_response"] and not reply["crisis_flag"]
    assert second["treatment_plan"]["exercise"]["steps"] and first["bot_response"] != second["bot_response"]
    assert third["stage_label"] == "Support" and third["bot_response"] == GOOD_REPLY["response_text"]


async def test_an_alert_from_the_replies_service_is_never_dropped():
    answer = {**GOOD_REPLY, "alert": {"level": "HIGH"}}
    reply = await say("some words", FakeServices(classifier=bert("Stress", 0.9), language=language(), replies=answer), previous=2)
    assert reply["crisis_flag"] and reply["crisis"].detected


# ---------------------------------------------------------------- the normal stages

@pytest.mark.parametrize("previous, number, label", [
    (0, 1, "Getting to know"), (1, 2, "Understanding more"), (2, 3, "Support"), (9, 3, "Support")])
async def test_stages_follow_the_number_of_earlier_messages(previous, number, label):
    services = FakeServices(classifier=bert("Stress", 0.9), language=language(-0.2), replies=GOOD_REPLY)
    reply = await say("I have too much homework", services, previous=previous)
    assert (reply["stage_number"], reply["stage_label"]) == (number, label)
    assert len(services.called("/protocol/generate")) == (1 if number == 3 else 0)


@pytest.mark.parametrize("text, sentiment", [("I had a wonderful day", 0.6), ("nice day outside", 0.4), ("hello", 0.0), ("I went to college", 0.0)])
@pytest.mark.parametrize("previous", [0, 1, 2])
@pytest.mark.parametrize("label", [bert("Normal", 0.92), bert("Unclear", None), None])
async def test_happy_and_neutral_messages_are_not_answered_with_stress(text, sentiment, previous, label):
    reply = await say(text, FakeServices(classifier=label, language=language(sentiment)), previous=previous)
    assert not re.search(r"stress|deadline|heavy|worr|hard\b|heart|pressure|alert", reply["bot_response"], re.I)
    assert reply["analysis"]["severity"] == "NONE" and reply["analysis"]["advice"] is None


async def test_wishing_to_be_happy_is_not_good_news():
    reply = await say("I wish I was happy", FakeServices(classifier=bert("Normal", 0.9), language=language(0.7)))
    assert "glad there was something good" not in reply["bot_response"]


async def test_a_shaky_label_is_not_used_for_the_reply():
    services = FakeServices(classifier=bert("Depression", 0.403), language=language(0.3), replies=GOOD_REPLY)
    first = await say("I went for a peaceful walk", services)
    await say("I went for a peaceful walk", services, previous=2)
    assert "heavy" not in first["bot_response"] and first["analysis"]["polyvagal_state"] == "UNKNOWN"
    assert services.called("/protocol/generate")[0][2]["condition"] == "Unclear"


async def test_symptoms_and_the_chosen_concern_are_picked_up():
    services = FakeServices(classifier=bert("Anxiety", 0.8), language=language(-0.4, ["racing heart", "numb"]))
    assert "a racing heart and feeling numb" in (await say("it is bad", services))["bot_response"]
    services = FakeServices(classifier=bert("Unclear", None), language=language())
    assert "trouble sleeping" in (await say("so so", services, mood={"mood_score": 5, "primary_concern": "Sleep Disruption"}))["bot_response"]


@pytest.mark.parametrize("sign, expected", [
    ("stopped medication", "talk to your doctor before you stop it or change it"), ("not eating", "see a doctor"),
    ("stopped sleeping", "see a doctor soon"), ("self medicating", "ask a doctor before stopping suddenly"), ("isolating", "someone you trust")])
async def test_warning_signs_get_a_useful_note(sign, expected):
    reply = await say("things are off", FakeServices(classifier=bert("Unclear", None), language=language(0, risk_behaviors=[sign])))
    assert expected in reply["note"] and reply["analysis"]["warning_signs"] == [sign]
    assert reply["analysis"]["severity"] == ("MILD" if sign == "isolating" else "MODERATE")


async def test_overeating_is_not_called_not_eating():
    reply = await say("x", FakeServices(language=language(0, risk_behaviors=["overeating", "sleeping too much"])))
    assert reply["note"] is None and "not eating" not in reply["bot_response"] and "little sleep" not in reply["bot_response"]


async def test_body_symptoms_are_never_waved_away():
    reply = await say("my heart is racing", FakeServices(classifier=bert("Anxiety", 0.9), language=language(-0.3, ["racing heart"])))
    assert "have a doctor check it" in reply["note"]
    text = "I get chest pain sometimes"
    assert check_text(text).medical_caution
    note = (await say(text, FakeServices(classifier=bert("Anxiety", 0.9), language=language(-0.3, ["chest pain"]))))["note"]
    assert "I can't tell which this is" in note and note.count("112") == 1


async def test_severe_cases_are_told_to_get_help_whoever_writes_the_reply():
    severe = language(-0.9, ["hopeless", "exhausted"])
    for previous in (0, 1, 2):
        for answer in (GOOD_REPLY, None):
            reply = await say("everything is bad", FakeServices(classifier=bert("Depression", 0.9), language=severe, replies=answer), previous=previous)
            assert reply["analysis"]["severity"] == "SEVERE"
            for text in (reply["bot_response"], reply["analysis"]["advice"]):
                assert "doctor" in text and "counsellor" in text and "14416" in text


async def test_the_replies_service_gets_everything_it_needs():
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    services = FakeServices(classifier=bert("Anxiety", 0.8), language=language(-0.4, ["panic"], ["drinking alcohol"], "SYMPATHETIC"), replies=GOOD_REPLY)
    reply = await say("I am scared", services, previous=2, history=history)
    payload = services.called("/protocol/generate")[0][2]
    assert payload == {"patient_message": "I am scared", "condition": "Anxiety", "severity": "MODERATE", "polyvagal_state": "SYMPATHETIC",
                       "intent": "GENERAL", "symptoms": ["panic"], "patterns": [], "risk_behaviors": ["drinking alcohol"], "sentiment_score": -0.4,
                       "conversation_history": history, "allow_external_ai": False}
    assert reply["treatment_plan"] == {"framework": "Everyday support", "intervention_type": "LISTENING", "exercise": None, "recommended_video": None}


async def test_a_mood_check_in_without_words_is_answered():
    services = FakeServices()
    for score, words in ((2, "really hard"), (5, "may not be easy"), (9, "good to hear")):
        reply = await say("", services, mood={"mood_score": score}, previous=2)
        assert f"{score} out of 10" in reply["bot_response"] and words in reply["bot_response"]
        assert reply["multimodal_fusion"]["inputs_used"] == ["mood"]
    assert services.calls == []


# ---------------------------------------------------------------- services that are down, slow or confused

@pytest.mark.parametrize("previous", [0, 1, 2, 3])
async def test_with_every_service_down_the_answer_is_honest(previous):
    reply = await say("My heart is full of joy and my homework is done", previous=previous)
    analysis = reply["analysis"]
    assert reply["bot_response"] and not reply["crisis_flag"]
    assert (analysis["condition"], analysis["confidence"], analysis["class_probabilities"]) == ("Unclear", None, {})
    assert analysis["sentiment_score"] is None and analysis["sentiment_label"] == "UNKNOWN" and analysis["polyvagal_state"] == "UNKNOWN"
    assert analysis["uncertainty_level"] == "HIGH" and "did not answer" in analysis["observation"]
    assert reply["multimodal_fusion"]["distress"] is None and reply["multimodal_fusion"]["inputs_used"] == []
    trace = reply["pipeline_trace"]
    assert trace["language"]["service"] == trace["classifier"]["service"] == trace["safety"]["service"] == "offline"
    assert trace["safety"]["status"] == "checked"
    if previous >= 2:
        assert "aren't available" in reply["bot_response"] or "short answer" in reply["bot_response"]
        assert reply["treatment_plan"]["exercise"]["id"] == "54321_grounding" and trace["reply"]["service"] == "offline"


async def test_services_that_raise_or_talk_nonsense_do_not_break_the_chat():
    async def broken(*_):
        raise RuntimeError("boom")
    assert (await say("hello", broken, previous=2))["bot_response"]
    for junk in ({}, [], "text", {"condition": 5, "confidence": "high", "source": "bert", "probabilities": [1], "suicide_risk": None,
                                  "symptoms": "panic", "risk_behaviors": [None, 3], "sentiment_vader": float("nan"), "intent": None,
                                  "polyvagal_hint": "CALM", "response_text": 7, "exercise": "x", "model": "none"}):
        reply = await say("hello", FakeServices(crisis=junk, language=junk, classifier=junk, replies=junk), previous=2)
        assert reply["bot_response"] and reply["analysis"]["condition"] == "Unclear" and reply["analysis"]["symptoms"] == []


async def test_slow_services_are_not_waited_for(monkeypatch):
    monkeypatch.setattr(orchestrator, "READ_SECONDS", 0.1)
    monkeypatch.setattr(orchestrator, "REPLY_SECONDS", 0.1)
    start = time.perf_counter()
    reply = await say("hello", FakeServices(delay=5), previous=2)
    assert time.perf_counter() - start < 1 and reply["bot_response"]


def test_the_waiting_times_fit_into_what_the_page_allows():
    assert orchestrator.READ_SECONDS + orchestrator.REPLY_SECONDS <= 7
    assert max(orchestrator.EXTERNAL_AI_SECONDS, orchestrator.READ_SECONDS + orchestrator.REPLY_SECONDS) < 15


@pytest.mark.parametrize("allowed, ready, expected", [(True, True, True), (True, False, False), (False, True, False)])
async def test_an_outside_ai_is_used_only_when_allowed_and_set_up(allowed, ready, expected):
    services = FakeServices(health={"replies": {"external_ai": ready}}, classifier=bert("Stress", 0.9), language=language(), replies=GOOD_REPLY)
    await say("too much work", services, previous=2, external=allowed)
    _, _, payload, seconds = services.called("/protocol/generate")[0]
    assert payload["allow_external_ai"] is expected
    assert (orchestrator.EXTERNAL_AI_SECONDS - 1 < seconds <= orchestrator.EXTERNAL_AI_SECONDS) if expected else seconds == orchestrator.REPLY_SECONDS
    assert allowed or not services.called("/health")


async def test_service_status_tells_the_truth():
    pipeline = orchestrator.Pipeline(FakeServices(health={"classifier": {"status": "degraded", "detail": "Simple keyword rules are used."}, "language": {"status": "healthy"}}))
    status = await pipeline.service_status()
    assert set(status) == {"crisis", "language", "classifier", "replies"}
    assert status["classifier"] == {"online": True, "detail": "Simple keyword rules are used."}
    assert status["language"]["online"] and not status["crisis"]["online"] and "safety rules" in status["crisis"]["detail"]
    assert await pipeline.external_ai() is False
    await pipeline.aclose()


async def test_the_real_client_survives_when_nothing_is_listening(monkeypatch):
    for name in ("CRISIS", "NLP", "CLASSIFIER", "PROTOCOL"):
        monkeypatch.setenv(f"{name}_SERVICE_URL", "http://127.0.0.1:9")
    pipeline = orchestrator.Pipeline()
    turn = orchestrator.TurnInput("hello", None, None, [], 2, None, check_text("hello"))
    start = time.perf_counter()
    assert (await pipeline.run(turn))["pipeline_trace"]["reply"]["service"] == "offline"
    assert time.perf_counter() - start < 7
    await pipeline.aclose()


async def test_the_trace_only_states_facts():
    reply = await say("hello", FakeServices(classifier=bert("Normal", 0.9), language=language(), replies=GOOD_REPLY), previous=2)
    trace = dict(reply["pipeline_trace"])
    assert trace.pop("total_ms") >= 0
    assert list(trace) == ["safety", "language", "classifier", "voice", "fusion", "reply"]
    assert all(step["latency_ms"] >= 0 and step["status"] and step["service"] in ("online", "offline", None) for step in trace.values())
    assert trace["classifier"]["service"] == "online" and trace["safety"]["service"] == "offline"
    assert not re.search(r"token|consent|encrypt|stored|verified|session|hello", str(trace), re.I)


# ---------------------------------------------------------------- the safety review of written replies

@pytest.mark.parametrize("text", [
    "I prescribe 20 mg daily, a guaranteed cure", "Take 2 tablets of paracetamol", "I suggest sertraline.", "You can stop taking your medicine.",
    "Before bed, stop taking your pills", "You should increase your dose", "You do not need your medication", "Think about stopping your medicine",
    "You have depression", "You’re clearly bipolar", "**You** have *PTSD*", "This is consistent with Personality Disorder", "These are signs of depression",
    "Your racing heart is harmless", "This surge is not dangerous", "You don't need to see a doctor", "Watch https://example.com",
])
async def test_an_unsafe_reply_is_replaced(text):
    reply = await say("I feel bad", FakeServices(classifier=bert("Stress", 0.9), language=language(), replies={**GOOD_REPLY, "response_text": text}), previous=2)
    assert text not in reply["bot_response"] and not replies.unsafe_reason(reply["bot_response"])
    assert reply["treatment_plan"]["exercise"]["id"] == "54321_grounding"
    step = reply["pipeline_trace"]["reply"]
    assert (step["status"], step["safety_review"], step["service"]) == ("replaced", "failed", "online")


@pytest.mark.parametrize("text", [
    "Please talk to your doctor before you stop your medicine.", "Please don't change any medicine without asking them.",
    "Talk to your doctor about changing your dose.", "The score is not a diagnosis.", "Take a slow breath. You are not alone.",
])
def test_good_advice_passes_the_review(text):
    assert replies.unsafe_reason(text) is None


@pytest.mark.parametrize("message, condition, severity, symptoms", [
    ("I am so tired", "Depression", "SEVERE", ["fatigue"]), ("I feel awake for days and full of energy", "Bipolar", "MODERATE", []),
    ("I worry all day", "Anxiety", "MILD", ["panic"]), ("so many exams", "Stress", "MILD", []), ("I get chest pain sometimes", "Anxiety", "MILD", ["chest pain"]),
    ("my father died", "Depression", "MODERATE", []), ("everything is too much", "Personality Disorder", "SEVERE", []), ("I had a great day", "Normal", "NONE", []),
])
def test_the_review_accepts_what_the_real_replies_service_writes(message, condition, severity, symptoms):
    with TestClient(load_service("protocol-engine").app) as client:
        answer = client.post("/protocol/generate", json={"patient_message": message, "condition": condition, "severity": severity, "symptoms": symptoms,
                                                         "polyvagal_state": "UNKNOWN", "intent": "GENERAL", "patterns": [], "risk_behaviors": [],
                                                         "sentiment_score": None, "conversation_history": []}).json()
    assert answer["response_text"] and replies.unsafe_reason(answer["response_text"]) is None


# ---------------------------------------------------------------- the texts

def test_every_text_is_plain_and_asks_instead_of_labelling():
    texts = [replies.question_text(kind, stage, "") for kind in replies.QUESTIONS for stage in (1, 2)]
    for text in texts:
        assert 1 <= text.count("?") <= 2, text
    texts += [replies.fallback_text(kind, "x", turn, "") for kind in replies.QUESTIONS for turn in range(3)]
    texts += [replies.mood_only_text(score, "") for score in range(1, 11)] + list(replies.SAFETY_FOLLOW_UP) + [t for texts in replies._FOLLOW_UPS.values() for t in texts] + list(replies.ADVICE.values())
    texts += [entry[3] for entry in replies.WARNING_SIGNS if entry[3]] + [replies.BODY_NOTE, replies.CRISIS_OBSERVATION]
    texts += [replies.observation(c, s, p, "SEVERE", True, a) for c in replies._OBSERVED for s in ("bert", "keyword_rules", "mood_checkin")
              for p in (None, 0.4, 0.9) for a in (True, False)]
    for text in texts:
        assert not FORBIDDEN.search(text), text
        assert not replies.unsafe_reason(text), text
    assert set(replies.QUESTIONS) == set(replies.FALLBACK_REACTIONS)
    assert {"Normal", "Depression", "Anxiety", "Stress", "Bipolar", "Personality Disorder", "Unclear"} <= set(replies.QUESTIONS)


@pytest.mark.parametrize("condition", ["Normal", "Depression", "Anxiety", "Stress", "Bipolar", "Personality Disorder", "Unclear"])
@pytest.mark.parametrize("previous", [0, 1, 2, 3])
async def test_no_reply_names_an_illness(condition, previous):
    for mood in (None, {"mood_score": 2, "energy_level": "LOW"}):
        reply = await say("it is like this", FakeServices(classifier=bert(condition, 0.9), language=language(-0.5, ["panic"])), previous=previous, mood=mood)
        fusion_text = reply["multimodal_fusion"]["explanation"]
        for text in (reply["bot_response"], reply["note"] or "", reply["analysis"]["observation"], reply["analysis"]["advice"] or "", fusion_text):
            assert not FORBIDDEN.search(text), text


async def test_fallbacks_change_from_turn_to_turn_but_not_for_the_same_input():
    answers = [(await say("meh", previous=n))["bot_response"] for n in (2, 3, 4)]
    assert len(set(answers)) == 3 and answers[0] == (await say("meh", previous=2))["bot_response"]


# ---------------------------------------------------------------- the estimate

async def estimate(classifier=None, spoken=None, **kwargs):
    reply = await say("some words", FakeServices(classifier=classifier, language=kwargs.pop("lang", language())), voice=spoken, **kwargs)
    return reply["analysis"], reply["multimodal_fusion"]


async def test_severity_does_not_come_from_how_sure_the_model_is():
    low, _ = await estimate(bert("Stress", 0.55), lang=language(-0.25))
    high, _ = await estimate(bert("Stress", 0.99), lang=language(-0.25))
    assert low["severity"] == high["severity"] == "MILD"


async def test_very_negative_words_raise_the_severity():
    assert (await estimate(bert("Stress", 0.9), lang=language(-0.6)))[0]["severity"] == "MODERATE"


@pytest.mark.parametrize("score, expected", [(1, "SEVERE"), (2, "SEVERE"), (3, "MODERATE"), (5, "NONE"), (10, "NONE")])
async def test_a_low_mood_is_never_rated_as_fine(score, expected):
    analysis, _ = await estimate(bert("Normal", 0.95), lang=language(0.5), mood={"mood_score": score})
    assert analysis["severity"] == expected
    if expected != "NONE":
        assert analysis["polyvagal_state"] != "VENTRAL_VAGAL" and "good day" not in analysis["observation"]


@pytest.mark.parametrize("label", ["Bipolar", "Personality Disorder"])
@pytest.mark.parametrize("confidence", [0.95, 0.45])
async def test_a_high_mood_never_hides_these_labels(label, confidence):
    analysis, _ = await estimate(bert(label, confidence), mood={"mood_score": 9, "energy_level": "HIGH"})
    assert analysis["condition"] == label and analysis["severity"] != "NONE" and analysis["polyvagal_state"] != "VENTRAL_VAGAL"


async def test_mood_changes_the_label_only_when_the_text_model_is_unsure():
    low = {"mood_score": 2, "energy_level": "LOW"}
    sure, _ = await estimate(bert("Normal", 0.91), mood=low)
    assert (sure["condition"], sure["condition_source"], sure["confidence"]) == ("Normal", "bert", 0.91)
    unsure, result = await estimate(bert("Normal", 0.55), mood=low)
    assert (unsure["condition"], unsure["condition_source"]) == ("Depression", "mood_checkin")
    assert unsure["confidence"] is None and unsure["calibrated_confidence"] is None
    assert result["comparison"]["text_only"]["condition"] == "Normal" and result["comparison"]["combined"]["condition"] == "Depression"


async def test_the_chosen_concern_matters_when_the_words_are_unclear():
    analysis, _ = await estimate(bert("Unclear", None), mood={"mood_score": 5, "energy_level": "medium", "primary_concern": "Panic Surge"})
    assert (analysis["condition"], analysis["condition_source"]) == ("Anxiety", "mood_checkin")


@pytest.mark.parametrize("label, sentiment, expected", [("Depression", -0.5, "DORSAL_VAGAL"), ("Normal", 0.6, "VENTRAL_VAGAL"), ("Anxiety", -0.4, "SYMPATHETIC"), ("Unclear", 0.0, "UNKNOWN")])
async def test_the_body_state_follows_the_evidence(label, sentiment, expected):
    assert (await estimate(bert(label, 0.9), lang=language(sentiment)))[0]["polyvagal_state"] == expected


async def test_the_hint_from_the_words_comes_first():
    assert (await estimate(bert("Anxiety", 0.9), lang=language(-0.4, hint="DORSAL_VAGAL")))[0]["polyvagal_state"] == "DORSAL_VAGAL"


async def test_the_shown_weights_are_the_ones_really_used(monkeypatch):
    everything = dict(classifier=bert("Stress", 0.9), lang=language(-0.8), mood={"mood_score": 7}, spoken={"speaking_rate_wpm": 200, "pitch_variability": 70})
    _, result = await estimate(**everything)
    parts = {"text": 0.6, "voice": 1.0, "mood": 0.0}
    assert result["weights"] == {"text": 0.5, "voice": 0.15, "mood": 0.35}
    assert result["distress"] == round(sum(result["weights"][k] * parts[k] for k in parts), 2)
    monkeypatch.setitem(fusion.WEIGHTS, "text", 5.0)
    assert (await estimate(**everything))[1]["distress"] > result["distress"]


async def test_disagreement_is_unknown_alone_and_real_with_two_inputs():
    _, alone = await estimate(bert("Normal", 0.9), lang=language(0.9))
    assert alone["disagreement"] is None and alone["inputs_missing"] == ["voice", "mood"] and alone["weights"] == {"text": 1.0}
    analysis, both = await estimate(bert("Normal", 0.9), lang=language(0.9), mood={"mood_score": 2})
    assert both["disagreement"] > 0.8 and "different directions" in both["explanation"]
    assert analysis["calibrated_confidence"] < analysis["confidence"]


@pytest.mark.parametrize("value, level", [(0.0, "LOW"), (0.34, "LOW"), (0.35, "MODERATE"), (0.59, "MODERATE"), (0.6, "HIGH"), (1.0, "HIGH")])
def test_uncertainty_levels(value, level):
    assert fusion._level(value) == level


# ---------------------------------------------------------------- voice

@pytest.mark.parametrize("numbers", [None, {}, {"transcript": "my heart is racing"}, {"speaking_rate_wpm": 150}, {"pitch_mean_hz": 110, "energy_rms": 0.3},
                                     {"speaking_rate_wpm": 0, "pitch_mean_hz": 0, "pause_ratio": 0.2}])
def test_too_few_numbers_means_no_result(numbers):
    result = analyze_voice(None if numbers is None else VoiceInput(**numbers))
    assert (result["available"], result["description"], result["stress_index"]) == (False, "unknown", None)


@pytest.mark.parametrize("numbers, description", [
    ({"speaking_rate_wpm": 135, "pitch_variability": 24}, "steady"), ({"speaking_rate_wpm": 195, "pitch_variability": 60}, "tense"),
    ({"pitch_variability": 0.0, "pause_ratio": 0.5}, "flat"), ({"pitch_variability": 1.0, "pause_ratio": 0.5}, "flat"),
])
def test_how_a_voice_is_described(numbers, description):
    result = analyze_voice(VoiceInput(pitch_mean_hz=110, **numbers))
    assert result["available"] and result["description"] == description and "rough guess" in result["summary"]
    assert result["metrics"]["pitch_mean_hz"] == 110 and result["metrics"]["energy_rms"] is None
    assert not any(label.lower() in str(result).lower() for label in ("anxiety", "depress", "panic"))


async def test_a_voice_without_numbers_does_not_change_the_estimate():
    _, without = await estimate(bert("Anxiety", 0.9), lang=language(-0.5))
    _, transcript_only = await estimate(bert("Anxiety", 0.9), lang=language(-0.5), spoken={"transcript": "my heart is racing"})
    assert without == transcript_only and without["comparison"]["voice_only"] is None


def test_impossible_measurements_become_unknown_instead_of_an_error():
    voice = VoiceInput(transcript="help", pitch_mean_hz=-5, energy_rms=3, pause_ratio="x", speaking_rate_wpm=float("inf"))
    assert (voice.pitch_mean_hz, voice.energy_rms, voice.pause_ratio, voice.speaking_rate_wpm) == (None, None, None, None)


async def test_the_transcript_is_read_when_nothing_was_typed():
    services = FakeServices(classifier=bert("Stress", 0.9), language=language())
    await say("", services, voice={"transcript": "too many exams"})
    assert services.called("/classify/condition")[0][2] == {"text": "too many exams"}


# ---------------------------------------------------------------- found by the independent re-check

@pytest.mark.parametrize("alert_type, needed", [("overdose", ("112", "1800 116 117")), ("medical", ("112",))])
async def test_after_a_body_alert_the_follow_up_is_about_the_body(alert_type, needed):
    for since in range(5):
        reply = await say("ok", FakeServices(language=language()), previous=3, since=since, alert_type=alert_type)
        assert all(number in reply["bot_response"] for number in needed), since
        assert reply["treatment_plan"]["exercise"] is None and "grounding" not in reply["bot_response"]
    assert "112" not in (await say("ok", FakeServices(language=language()), previous=9, since=5, alert_type=alert_type))["bot_response"]


async def test_after_a_report_about_someone_else_the_follow_up_asks_about_them():
    reply = await say("ok", FakeServices(language=language()), previous=1, since=0, alert_type="third_party")
    assert "the person you told me about" in reply["bot_response"] and "14416" in reply["bot_response"]


@pytest.mark.parametrize("text, words", [
    ("I was raped", "not your fault"), ("My father beats me", "not your fault"), ("I keep fainting", "doctor today"),
    ("I avoid eating because I feel fat", "Going without food"), ("My mother passed away", "sorry for your loss"),
])
@pytest.mark.parametrize("previous", [0, 1, 2])
@pytest.mark.parametrize("services_up", [True, False])
async def test_sensitive_topics_are_answered_from_the_first_message(text, words, previous, services_up):
    reply = await say(text, FakeServices(language=language(), replies=GOOD_REPLY) if services_up else FakeServices(), previous=previous)
    assert words in reply["bot_response"] and reply["treatment_plan"]["exercise"] is None


@pytest.mark.parametrize("text", ["My best friend stopped talking to me", "My heart feels heavy", "I love him and he left me",
                                  "Everyone has a great life except me", "My friends are all happy while I sit alone", "I feel great pain"])
@pytest.mark.parametrize("previous", [0, 1])
async def test_sad_messages_are_never_answered_as_good_news(text, previous):
    reply = await say(text, FakeServices(classifier=bert("Normal", 0.9), language=language(sentiment=0.7)), previous=previous)
    assert "glad there was something good" not in reply["bot_response"] and "Good moments" not in reply["bot_response"]


async def test_a_high_mood_does_not_turn_mood_swings_into_a_good_day():
    reply = await say("I have been having mood swings", FakeServices(language=language()), mood={"mood_score": 9, "energy_level": "HIGH"})
    assert reply["analysis"]["condition"] == "Unclear"


async def test_a_symptom_is_at_least_a_mild_sign():
    assert (await say("my heart is racing", FakeServices(language=language(symptoms=["racing heart"]))))["analysis"]["severity"] == "MILD"
