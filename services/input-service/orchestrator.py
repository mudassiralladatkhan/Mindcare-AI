"""Turns one chat message into one reply.

  1. The safety rules have already run (the gateway does that). If they found danger, the alert is the whole reply and
     nothing else is waited for.
  2. Otherwise three services read the text at the same time: crisis (its optional trained model), language, classifier.
  3. multimodal_fusion.py combines the words, the voice and the mood check-in into one rough estimate.
  4. The reply is a safety follow-up after a recent alert, questions for the first two messages, and after that a
     suggestion from the replies service.

Any service may be down or slow. The chat then says less, but it always answers and never invents what is missing.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx

import replies
from crisis_rules import CrisisResult, build_alert, medical_caution_text, possible_risk
from plain_text import plain
from sensitive_topics import find_topic
from multimodal_fusion import LIKELY_FROM, MoodCheckin, find_concern, fuse
from settings import service_url
from voice_analyzer import VoiceInput, analyze_voice

logger = logging.getLogger("orchestrator")

# Seconds we are prepared to wait. The page gives up after 15.
READ_SECONDS = 2.5          # the three services that read the text, all at the same time
REPLY_SECONDS = 3.0         # the replies service
EXTERNAL_AI_SECONDS = 11.0  # the whole turn, when an outside AI may write the reply
HEALTH_SECONDS = 1.0

SERVICES = {"crisis": ("CRISIS", 8005), "language": ("NLP", 8002), "classifier": ("CLASSIFIER", 8003), "replies": ("PROTOCOL", 8004)}
WHEN_OFFLINE = {
    "crisis": "Not answering. The built-in safety rules still check every message.",
    "language": "Not answering. Symptoms and mood words are not picked up.",
    "classifier": "Not answering. Messages are not given a label.",
    "replies": "Not answering. The chat uses short built-in replies instead.",
}

LABELS = ("Normal", "Depression", "Suicidal", "Anxiety", "Stress", "Bipolar", "Personality Disorder", "Unclear")
STAGE_LABELS = {1: "Getting to know", 2: "Understanding more", 3: "Support"}
NO_STAGE = 0  # alerts and safety follow-ups are outside the three numbered stages

# post(service, path, payload, timeout) gives the JSON answer, or None. A payload of None means a GET request.
Post = Callable[[str, str, Optional[Dict[str, Any]], float], Awaitable[Optional[Dict[str, Any]]]]


@dataclass
class TurnInput:
    text: str
    voice: Optional[VoiceInput]
    mood: Optional[MoodCheckin]
    history: List[Dict[str, str]]        # {"role": "user" or "assistant", "content"}, oldest first
    previous_turns: int                  # messages this person sent earlier in this chat
    turns_since_alert: Optional[int]     # 0 = their previous message raised an alert, None = no recent alert
    crisis: CrisisResult                 # what the safety rules found in the typed text, the transcript and the mood
    allow_external_ai: bool = False
    alert_type: Optional[str] = None     # the kind of that recent alert: self, overdose, medical or third_party


@dataclass
class _Reading:
    """What the services said about the text, with anything malformed left out."""
    answered: Dict[str, bool]
    condition: str = "Unclear"
    source: str = "keyword_rules"
    confidence: Optional[float] = None
    probabilities: Dict[str, float] = field(default_factory=dict)
    risk_flagged: bool = False  # by the optional crisis model
    risk_hinted: bool = False   # by the classifier, which is often wrong about this
    safety_model: str = "not_asked"
    symptoms: List[str] = field(default_factory=list)
    warning_signs: List[str] = field(default_factory=list)
    patterns: List[str] = field(default_factory=list)
    intent: str = "GENERAL"
    hint: Optional[str] = None
    sentiment: Optional[float] = None
    sentiment_label: str = "UNKNOWN"


def _number(value: Any, low: float, high: float) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value) if low <= value <= high else None


def _strings(value: Any) -> List[str]:
    return [v for v in value if isinstance(v, str) and v.strip()] if isinstance(value, list) else []


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _read(crisis: Optional[Dict], language: Optional[Dict], classifier: Optional[Dict]) -> _Reading:
    reading = _Reading(answered={"crisis": crisis is not None, "language": language is not None, "classifier": classifier is not None})
    model = _dict(_dict(crisis).get("model"))
    reading.risk_flagged = model.get("flagged") is True
    reading.safety_model = str(model.get("status") or "unknown") if crisis is not None else "no_answer"

    if classifier:
        if classifier.get("condition") in LABELS:
            reading.condition = classifier["condition"]
        if classifier.get("source") == "bert":  # only the trained model has a real confidence
            reading.source = "bert"
            reading.confidence = _number(classifier.get("confidence"), 0, 1)
            reading.probabilities = {k: p for k, v in _dict(classifier.get("probabilities")).items()
                                     if k in LABELS and (p := _number(v, 0, 1)) is not None}
        if _dict(classifier.get("suicide_risk")).get("flagged") is True or reading.condition == "Suicidal":
            reading.risk_hinted = True
        if reading.condition in ("Suicidal", "Unclear"):
            # Risk is handled by the alert. If the person plainly denied it, the label would contradict them.
            reading.condition, reading.confidence = "Unclear", None

    if language:
        reading.symptoms = _strings(language.get("symptoms"))
        reading.warning_signs = _strings(language.get("risk_behaviors"))
        reading.patterns = _strings(language.get("patterns_detected"))
        reading.intent = language["intent"] if isinstance(language.get("intent"), str) else "GENERAL"
        if language.get("polyvagal_hint") in ("VENTRAL_VAGAL", "SYMPATHETIC", "DORSAL_VAGAL"):
            reading.hint = language["polyvagal_hint"]
        reading.sentiment = _number(language.get("sentiment_vader"), -1, 1)
        if reading.sentiment is not None and language.get("sentiment_label") in ("POSITIVE", "NEUTRAL", "NEGATIVE"):
            reading.sentiment_label = language["sentiment_label"]
    return reading


def _step(status: str, latency_ms: float = 0.0, service: Optional[str] = None, **facts: Any) -> Dict[str, Any]:
    """One entry of the pipeline trace. service is "online", "offline", or None when no service was asked."""
    return {"status": status, "latency_ms": round(latency_ms, 1), "service": service, **facts}


def _ms_since(start: float) -> float:
    return (time.perf_counter() - start) * 1000


class Pipeline:
    def __init__(self, post: Optional[Post] = None) -> None:
        self._client: Optional[httpx.AsyncClient] = None
        if post is None:
            self._urls = {name: service_url(*where) for name, where in SERVICES.items()}
            # trust_env=False: private messages to our own services must never travel through a configured proxy.
            # Loading the certificates takes seconds on some computers and is only needed when an address uses https.
            self._client = httpx.AsyncClient(trust_env=False, verify=any(url.startswith("https:") for url in self._urls.values()))
            post = self._http
        self._post = post

    async def _http(self, service: str, path: str, payload: Optional[Dict[str, Any]], timeout: float) -> Optional[Dict[str, Any]]:
        url = self._urls[service] + path
        limits = httpx.Timeout(timeout, connect=min(1.0, timeout))
        if payload is None:
            answer = await self._client.get(url, timeout=limits)
        else:
            answer = await self._client.post(url, json=payload, timeout=limits)
        if answer.status_code != 200:
            # The body is not logged, because it can repeat what the person wrote.
            logger.error("The %s service answered %s with status %s", service, path, answer.status_code)
            return None
        return answer.json()

    async def _ask(self, service: str, path: str, payload: Optional[Dict[str, Any]], timeout: float) -> Tuple[Optional[Dict[str, Any]], float]:
        """(answer or None, milliseconds). Never raises and never takes longer than the timeout."""
        start = time.perf_counter()
        try:
            answer = await asyncio.wait_for(self._post(service, path, payload, timeout), timeout)
        except Exception as error:  # refused, too slow, not JSON ... for the chat it is all the same: no answer
            logger.warning("No answer from the %s service (%s)", service, type(error).__name__)
            answer = None
        return (answer if isinstance(answer, dict) else None), _ms_since(start)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def service_status(self) -> Dict[str, Dict[str, Any]]:
        async def one(name: str) -> Dict[str, Any]:
            health, _ = await self._ask(name, "/health", None, HEALTH_SECONDS)
            if health is None:
                return {"online": False, "detail": WHEN_OFFLINE[name]}
            detail = health.get("detail")
            if not isinstance(detail, str) or not detail:
                detail = "Working, with some parts missing." if health.get("status") == "degraded" else "Working."
            return {"online": True, "detail": detail}

        found = await asyncio.gather(*(one(name) for name in SERVICES))
        return dict(zip(SERVICES, found))

    async def external_ai(self) -> bool:
        """True when the replies service says that an outside AI is set up."""
        health, _ = await self._ask("replies", "/health", None, HEALTH_SECONDS)
        return _dict(health).get("external_ai") is True

    async def run(self, turn: TurnInput) -> Dict[str, Any]:
        start = time.perf_counter()
        voice = analyze_voice(turn.voice)
        voice_step = _step("done" if voice["available"] else "skipped", _ms_since(start), detail=voice["summary"])
        if turn.crisis.detected:
            return self._alert_reply(turn.crisis, voice, voice_step, start)

        # Typed words win over the transcript, because people correct what the microphone misheard. The safety rules
        # have checked both.
        text = (turn.text or "").strip() or ((turn.voice.transcript or "").strip() if turn.voice else "")
        stage = min(max(turn.previous_turns, 0), 2) + 1
        following_up = replies.follows_up(turn.turns_since_alert, turn.alert_type)

        async def outside_ai_allowed() -> bool:
            wanted = turn.allow_external_ai and text and stage == 3 and not following_up
            return bool(wanted) and await self.external_ai()

        nothing: Tuple[None, float] = (None, 0.0)
        crisis, language, classifier = nothing, nothing, nothing
        use_external_ai = False
        if text:
            crisis, language, classifier, use_external_ai = await asyncio.gather(
                self._ask("crisis", "/crisis/check", {"text": text}, READ_SECONDS),
                self._ask("language", "/nlp/analyze", {"text": text}, READ_SECONDS),
                self._ask("classifier", "/classify/condition", {"text": text}, READ_SECONDS),
                outside_ai_allowed(),
            )
        reading = _read(crisis[0], language[0], classifier[0])
        if not text:
            reading.source, reading.safety_model = "mood_checkin", "not_asked"

        def service_step(name: str, call: Tuple[Any, float], **facts: Any) -> Dict[str, Any]:
            if not text:
                return _step("skipped", detail="There was no text to read.")
            online = reading.answered[name]
            return _step("done" if online else "no_answer", call[1], "online" if online else "offline", **facts)

        trace = {
            # The safety rules never depend on a service, so this step is always "checked".
            "safety": _step("checked", crisis[1], ("online" if reading.answered["crisis"] else "offline") if text else None,
                            found=turn.crisis.level, model=reading.safety_model),
            "language": service_step("language", language),
            "classifier": service_step("classifier", classifier, source=reading.source if reading.answered["classifier"] else None),
            "voice": voice_step,
        }
        # On our test messages the classifier's warning alone was wrong 54 times out of 61, but together with a check-in
        # from the rules it was right 18 times out of 19. So alone it adds a careful note, and together they raise an alert.
        if (reading.risk_flagged or (reading.risk_hinted and turn.crisis.level == "CHECK_IN")) and not turn.crisis.denied:
            return self._alert_reply(possible_risk("MODEL"), voice, voice_step, start, trace)

        fusion_start = time.perf_counter()
        estimate = fuse(
            condition=reading.condition, source=reading.source, confidence=reading.confidence, sentiment=reading.sentiment,
            symptoms=reading.symptoms, warning_signs=reading.warning_signs,
            serious_sign=replies.has_serious_sign(reading.warning_signs), language_hint=reading.hint,
            voice=voice, mood=turn.mood, has_text=bool(text),
        )
        trace["fusion"] = _step("done", _ms_since(fusion_start), inputs_used=estimate["fusion"]["inputs_used"])

        severity = estimate["severity"]
        # A label that is more likely wrong than right is shown as uncertain, but the reply is not built on it.
        unlikely = estimate["confidence"] is not None and estimate["confidence"] < LIKELY_FROM
        condition = "Unclear" if unlikely else estimate["condition"]
        plan = {"framework": "Listening", "intervention_type": "OPEN_QUESTIONS", "exercise": None, "recommended_video": None}
        written = _step("done", detail="Written from the built-in texts.")
        noticed = replies.picked_up(reading.symptoms, reading.warning_signs, find_concern(turn.mood)[1])

        topic = find_topic(plain(text), reading.warning_signs, bereaved=turn.crisis.kind == "BEREAVEMENT") if text else None
        if following_up:
            stage, label = NO_STAGE, "Checking in"
            bot_text = replies.follow_up_text(turn.turns_since_alert, turn.alert_type)
            if turn.turns_since_alert == 1 and turn.alert_type in (None, "self"):
                plan["exercise"] = replies.GROUNDING_EXERCISE
        elif topic:
            label = STAGE_LABELS[stage]
            bot_text = replies.sensitive_text(topic, turn.history)
        elif not text:
            label = STAGE_LABELS[stage]
            bot_text = (replies.mood_only_text(turn.mood.mood_score, noticed) if turn.mood
                        else replies.question_text("Unclear", 1, ""))
        else:
            label = STAGE_LABELS[stage]
            kind = replies.reply_kind(condition, text, reading.sentiment, severity, bool(reading.symptoms or reading.warning_signs))
            if stage < 3:
                bot_text = replies.question_text(kind, stage, noticed)
            else:
                seconds = max(REPLY_SECONDS, EXTERNAL_AI_SECONDS - (time.perf_counter() - start)) if use_external_ai else REPLY_SECONDS
                answer, took = await self._ask("replies", "/protocol/generate", {
                    "patient_message": text, "condition": condition, "severity": severity,
                    "polyvagal_state": estimate["polyvagal_state"], "intent": reading.intent, "symptoms": reading.symptoms,
                    "patterns": reading.patterns, "risk_behaviors": reading.warning_signs, "sentiment_score": reading.sentiment,
                    "conversation_history": turn.history, "allow_external_ai": use_external_ai,
                }, seconds)
                if answer and answer.get("alert"):
                    # The replies service only does this when it sees danger. That must never be lost.
                    trace["reply"] = _step("done", took, "online", detail="The replies service raised an alert.")
                    return self._alert_reply(possible_risk("MODEL"), voice, voice_step, start, trace)
                bot_text, plan, written = self._stage_three(answer, took, kind, text, turn.previous_turns, noticed)

        if not following_up:
            bot_text = replies.with_severe_advice(bot_text, severity)
        trace["reply"] = written
        trace["total_ms"] = round(_ms_since(start), 1)

        return {
            "bot_response": bot_text,
            "stage_number": stage,
            "stage_label": label,
            "crisis_flag": False,
            "alert": None,
            "note": self._note(turn.crisis, reading, bot_text),
            "analysis": {
                "condition": estimate["condition"],
                "condition_source": estimate["condition_source"],
                "confidence": estimate["confidence"],
                "calibrated_confidence": estimate["calibrated_confidence"],
                "severity": severity,
                "polyvagal_state": estimate["polyvagal_state"],
                "symptoms": reading.symptoms,
                "warning_signs": reading.warning_signs,
                "intent": reading.intent,
                "patterns": reading.patterns,
                "sentiment_score": reading.sentiment,
                "sentiment_label": reading.sentiment_label,
                "class_probabilities": reading.probabilities,
                "uncertainty": estimate["uncertainty"],
                "uncertainty_level": estimate["uncertainty_level"],
                "observation": replies.observation(estimate["condition"], estimate["condition_source"], estimate["confidence"],
                                                   severity, bool(text), reading.answered["classifier"]),
                "advice": replies.ADVICE.get(severity),
            },
            "voice_analysis": voice,
            "multimodal_fusion": estimate["fusion"],
            "treatment_plan": plan,
            "pipeline_trace": trace,
            "crisis": turn.crisis,
        }

    @staticmethod
    def _stage_three(answer: Optional[Dict[str, Any]], took: float, kind: str, text: str, previous_turns: int,
                     noticed: str) -> Tuple[str, Dict[str, Any], Dict[str, Any]]:
        """(reply text, treatment plan, trace entry) from the replies service, or from our own texts if it cannot be used."""
        written_text = answer.get("response_text") if answer else None
        usable = isinstance(written_text, str) and bool(written_text.strip())
        problem = replies.unsafe_reason(written_text) if usable else None
        if usable and not problem:
            plan = {
                "framework": answer.get("framework_used") or "Support",
                "intervention_type": answer.get("intervention_type") or "SUPPORT",
                "exercise": _dict(answer.get("exercise")) or None,
                "recommended_video": _dict(answer.get("recommended_video")) or None,
            }
            by = "an outside AI" if answer.get("generated_by") == "openai" else "the replies service"
            return written_text, plan, _step("done", took, "online", safety_review="passed", detail=f"Written by {by}.")

        plan = {"framework": "Grounding", "intervention_type": "SIMPLE_SUPPORT", "exercise": replies.GROUNDING_EXERCISE,
                "recommended_video": None}
        if problem:
            step = _step("replaced", took, "online", safety_review="failed",
                         detail=f"The written reply was not shown because of {problem}. A built-in text was used instead.")
        else:
            step = _step("no_answer", took, "offline" if answer is None else "online", safety_review="not needed",
                         detail="The replies service gave no usable answer. A built-in text was used instead.")
        return replies.fallback_text(kind, text, previous_turns, noticed), plan, step

    @staticmethod
    def _note(crisis: CrisisResult, reading: _Reading, bot_text: str) -> Optional[str]:
        notes = []
        if crisis.medical_caution and medical_caution_text() not in bot_text:  # the replies service adds it on its own
            notes.append(medical_caution_text())
        if crisis.level == "CHECK_IN":
            notes.append(build_alert(crisis)["message"])
        elif reading.risk_flagged or reading.risk_hinted:
            # If they said plainly that they are not at risk, we believe it, but leave the door open.
            notes.append(build_alert(CrisisResult("CHECK_IN", "SELF", "DENIED" if crisis.denied else "WORDS"))["message"])
        notes += replies.notes_for(reading.symptoms, reading.warning_signs,
                                   about_body=not crisis.medical_caution and "have a doctor check it" not in bot_text)
        return "\n\n".join(notes) or None

    @staticmethod
    def _alert_reply(crisis: CrisisResult, voice: Dict[str, Any], voice_step: Dict[str, Any], start: float,
                     trace: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """The alert is the whole reply: no questions, exercise or video next to it."""
        alert = build_alert(crisis)
        skipped = _step("skipped", detail="Not needed, because the safety check comes first.")
        steps = {"language": skipped, "classifier": skipped, "voice": voice_step, "fusion": skipped, "reply": skipped, **(trace or {})}
        safety = steps.pop("safety", None) or _step("alert", _ms_since(start), model="not_asked")
        full_trace = {"safety": {**safety, "status": "alert", "found": crisis.level, "reason": crisis.kind}, **steps,
                      "total_ms": round(_ms_since(start), 1)}
        about_self = crisis.category == "SELF"
        named = about_self and (crisis.level == "CRITICAL" or crisis.kind == "MODEL")
        return {
            "bot_response": alert["message"],
            "stage_number": NO_STAGE,
            "stage_label": "Safety first",
            "crisis_flag": True,
            "alert": alert,
            "note": None,
            "analysis": {
                "condition": "Suicidal" if named else "Unclear",
                "condition_source": "crisis_rules",
                "confidence": None,
                "calibrated_confidence": None,
                "severity": "CRITICAL" if crisis.level == "CRITICAL" else "SEVERE",
                "polyvagal_state": "UNKNOWN",
                "symptoms": [],
                "warning_signs": [],
                "intent": "GENERAL",
                "patterns": [],
                "sentiment_score": None,
                "sentiment_label": "UNKNOWN",
                "class_probabilities": {},
                "uncertainty": 1.0,  # nothing was estimated, so nothing is known apart from the alert
                "uncertainty_level": "HIGH",
                "observation": replies.CRISIS_OBSERVATION,
                "advice": replies.ADVICE["SEVERE"] if about_self else None,
            },
            "voice_analysis": voice,
            "multimodal_fusion": None,
            "treatment_plan": {"framework": "Safety first", "intervention_type": "SAFETY", "exercise": None, "recommended_video": None},
            "pipeline_trace": full_trace,
            "crisis": crisis,
        }
