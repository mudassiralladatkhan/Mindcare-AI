"""Chooses what to say and which exercise to offer, using fixed rules.

The order of the checks in choose_reply matters: physical symptoms, violence and grief come before anything
that looks like an anxiety exercise.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional, Set, Tuple

from pydantic import BaseModel, Field, field_validator, model_validator

from crisis_rules import CrisisResult, check_text, medical_caution_text
from plain_text import plain
from sensitive_topics import SENSITIVE_TEXTS, find_topic, says_good_news
from protocol_exercises import EXERCISES, video_for


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=5000)


class Turn(BaseModel):
    """What the gateway knows about the newest message."""
    patient_message: str = Field(max_length=5000)
    condition: str = "Unclear"
    severity: str = "NONE"
    polyvagal_state: str = "UNKNOWN"
    intent: str = "GENERAL"
    symptoms: List[str] = []
    patterns: List[str] = []
    risk_behaviors: List[str] = []
    sentiment_score: Optional[float] = None
    conversation_history: List[HistoryMessage] = []
    allow_external_ai: bool = False

    @model_validator(mode="before")
    @classmethod
    def _null_means_unknown(cls, data: Any) -> Any:
        """The language service sends null for things it could not tell. The defaults above mean the same."""
        return {k: v for k, v in data.items() if v is not None} if isinstance(data, dict) else data

    @field_validator("condition", "severity", "polyvagal_state", "intent")
    @classmethod
    def _one_spelling(cls, value: str) -> str:
        """"PERSONALITY_DISORDER" and "Personality Disorder" both become "personality disorder"."""
        return " ".join(re.split(r"[\s_-]+", value.strip().lower()))

    @field_validator("symptoms", "patterns", "risk_behaviors")
    @classmethod
    def _lower_case(cls, values: List[str]) -> List[str]:
        return [v.strip().lower().replace("_", " ") for v in values]

    @property
    def severe(self) -> bool:
        return self.severity == "severe"


class Reply(BaseModel):
    situation: str
    text: str
    framework: str
    exercise: Optional[Dict[str, Any]] = None
    video: Optional[Dict[str, Any]] = None
    needed_notes: List[str] = []  # must be in the answer, whoever writes it
    fixed_text: bool = False      # too sensitive to let an outside AI write it


# Part of a symptom name -> (group, how to repeat it back to the person)
_SYMPTOMS: Dict[str, Tuple[str, str]] = {
    "racing heart": ("body", "a racing heart"), "palpitation": ("body", "palpitations"), "pounding": ("body", "a pounding heart"),
    "panic": ("body", "panic"), "trembl": ("body", "trembling"), "shak": ("body", "shaking"), "sweat": ("body", "sweating"),
    "headache": ("body", "a headache"), "nausea": ("unsteady", "nausea"), "dizz": ("unsteady", "dizziness"),
    "lighthead": ("unsteady", "feeling light-headed"), "breath": ("unsteady", "trouble with your breathing"),
    "numb": ("numb", ""), "empty": ("numb", ""), "emptiness": ("numb", ""), "depersonal": ("numb", ""), "dereal": ("numb", ""), "unreal": ("numb", ""),
    "anger": ("anger", ""), "angry": ("anger", ""), "irritab": ("anger", ""),
    "insomnia": ("sleep", ""), "sleep": ("sleep", ""),
    "exhaust": ("low", ""), "fatigue": ("low", ""), "tired": ("low", ""), "withdrawn": ("low", ""),
    "isolat": ("low", ""), "lonel": ("low", ""),
    "worthless": ("self-critical", ""), "hopeless": ("self-critical", ""), "guilt": ("self-critical", ""),
    "crying": ("sad", ""), "low mood": ("sad", ""), "anxiety": ("anxious", ""),
}

# All of these are matched against plain_text.plain(text): lower case, no apostrophes, "cant" for "cannot".
_CHEST = re.compile(r"(?<!no )\bchest (?!isnt|doesnt|didnt|wasnt)(?:\w+ ){0,3}(?:tight|heav|pain|hurt|burn|press|squeez)")
# Avoiding these can be sensible or necessary, so "go back in small steps" would be the wrong advice.
_GOOD_REASON_TO_AVOID = re.compile(
    r"\b(?:inhaler|asthma|allerg\w*|epipen|insulin|diabet\w*|medicines?|medication|tablets?|doctor|hospital|epilep\w*|seizures?"
    r"|heart (?:problem|condition|disease)|pregnan\w*|injur\w*|alcohol|drinking|drunk|drugs?|smoking|violen\w*|abus\w*|harass\w*|unsafe|dangerous)\b")
_THANKS = re.compile(
    r"(?:ok |okay |alright )?(?:thanks|thank you|thankyou|thx|dhanyavaad|dhanyavad|shukriya)"
    r"(?: (?:so much|a lot|very much|you|bro|for (?:this|that|listening|your help|the help)|that helped|it helped))*[ .!,]*")

_SEVERE_NOTE = ("This sounds like more than anyone should carry alone. Please talk to a doctor or a counsellor about it soon. "
                "You can also call **Tele-MANAS on 14416**. It is free, day and night.")
_BODY_NOTE = "About {felt}: if this is new, strong or does not settle, please have a doctor check it. If it feels like an emergency, call **112**."

# Two versions of most texts, so that a person does not read the same words twice in a row.
_TEXTS: Dict[str, List[str]] = {
    "chest": ["Thank you for telling me about this. Let's think about your body first."],
    **SENSITIVE_TEXTS,
    "good_news": [
        "I'm really glad to hear that. Thank you for sharing it with me! What did you enjoy the most?",
        "That's lovely to hear. I hope you can take a moment to enjoy it. What do you think helped?"],
    "thanks": ["You're welcome. I'm here whenever you want to talk."],
    "questionnaire": [
        "You can fill in the PHQ-9 and GAD-7 questionnaires in this app. They ask about the last two weeks. "
        "The score is not a diagnosis, but it can be useful to show to a doctor or a counsellor."],
    "mood_swings": [
        "Big changes in mood and energy can be exhausting. Regular sleep and a steady day can help a little.\n\n"
        "Please contact a doctor, or the doctor who already knows you, especially if you are sleeping very little, spending much more than usual "
        "or feeling out of control. Please don't change any medicine without asking them.",
        "Thank you for telling me how things are going. When mood and energy shift a lot, keeping the day simple and steady can help.\n\n"
        "Please let your doctor know about these changes soon, and ask them before you change any medicine."],
    "strong_feelings": [
        "It sounds as if your feelings are very strong right now. Feelings like that can be hard to be in, and they do change with time.",
        "That sounds really intense. You don't have to solve everything while the feeling is this strong."],
    "uncertainty": [
        "Not knowing for sure can feel almost unbearable, and it makes sense that you want an answer. "
        "Being told \"it's fine\" often helps only for a short while, and then the doubt comes back.\n\n"
        "This is about worries that return after they have been answered. If you have a new or strong physical symptom, please do ask a doctor.",
        "I can hear how much you want to be sure. I can't promise you an answer, but we can make a little room for not knowing.\n\n"
        "If this is about a new or strong physical symptom, please see a doctor about it. That is a good reason to ask."],
    "avoidance": [
        "It makes sense to stay away from things that frighten you. The trouble is that the fear often grows when we do. "
        "Going back in small steps can help, at your own pace and ideally with a therapist.",
        "Staying away brings relief at first, and it can also make life smaller. "
        "You don't have to jump in. Very small steps are enough, ideally planned with a therapist."],
    "what_if": [
        "Those \"what if\" thoughts can be really frightening. Often there is a first wave of fear, and then a second one that comes from the "
        "\"what if\" itself. Telling the two apart can take away some of its force.",
        "It sounds as if one frightening thought is pulling in the next. Let's slow that down a little."],
    "techniques": [
        "Trying one technique after another can be tiring, especially when none of them seems to work. "
        "You are not doing anything wrong, and it is okay to leave them alone for now.\n\nWhat has been on your mind the most?",
        "You have already tried a lot. Let's not add another exercise today.\n\nWould you like to tell me what started this?"],
    "body": [
        "You mentioned {felt}. That can be frightening. Fear and stress can do this to the body, but so can other things.",
        "I'm sorry you are dealing with {felt}. Stress and fear can cause this. Other things can too, so it is worth taking seriously."],
    "numb": [
        "Feeling numb or empty can be strange and lonely. It can happen when things have been too much for a long time. "
        "It doesn't mean that you are broken.",
        "Thank you for telling me, even though it may be hard to feel much right now. Let's keep things small and simple."],
    "anger": [
        "It sounds as if something has really got to you. Anger often shows that something matters to you.\n\nWhat happened?",
        "That sounds really frustrating. It's okay to be angry. A short pause can help you choose what to do with it."],
    "sleep": [
        "Not sleeping well makes everything else harder. I'm sorry you are going through that. "
        "If it goes on for more than a few weeks, a doctor can help.\n\nWhat is usually on your mind when you can't sleep?",
        "Bad nights can really wear you down. Something slow and quiet before bed can help a little."],
    "low": [
        "That sounds heavy, and I'm glad you told me. When everything feels like this, even small things can take a lot of effort. "
        "That is not laziness.\n\nWhat has been the hardest part of today?",
        "I'm sorry it feels this way. You don't need to fix everything today. One small thing is enough."],
    "worry": [
        "That sounds like a lot of worry to carry around. When we are anxious, the mind often goes straight to the worst case.\n\n"
        "What are you most afraid might happen?",
        "I can hear how worried you are. Putting a worry into words can make it a little easier to look at."],
    "pressure": [
        "That sounds like a lot of pressure at once. No wonder it feels like too much.\n\nWhich part is weighing on you the most?",
        "You have a lot on your plate. It can help to look at one piece at a time instead of all of it together."],
    "heavy": [
        "Thank you for telling me. This sounds really hard, and you don't have to find the right words for it.",
        "I'm sorry things are this hard right now. I'm glad you are still talking about it."],
    "question": [
        "That is a fair question. I'm an automated program with a limited set of answers, and I can't check your health or tell you for certain. "
        "If it is about your body, a doctor is the right person to ask. For advice that fits your life, a counsellor can help.\n\n"
        "Can you tell me a bit more about what is behind the question?",
        "I'd like to help with that, though I only have a limited set of suggestions. "
        "What have you tried so far, and what would make things a little easier right now?"],
    "hard": [
        "I'm sorry, that sounds hard. Thank you for telling me.\n\nWhat has been the most difficult part?",
        "That sounds difficult. I'm listening. Would you like to tell me more about it?"],
    "check_in": ["Thank you for checking in. How has your day been so far?", "Thanks for checking in again. Is there anything on your mind?"],
    "listening": [
        "Thank you for telling me. How are you feeling about it?",
        "I'm listening. Would you like to tell me a bit more?",
        "Thanks for sharing that with me. What has been on your mind the most?"],
}


def _felt(turn: Turn) -> Tuple[Set[str], str]:
    """The groups of symptoms the person mentioned, and the physical ones in words."""
    found = [value for symptom in turn.symptoms for part, value in _SYMPTOMS.items() if part in symptom]
    phrases = list(dict.fromkeys(phrase for _, phrase in found if phrase))[:3]
    words = " and ".join([", ".join(phrases[:-1]), phrases[-1]] if len(phrases) > 1 else phrases)
    return {group for group, _ in found}, words


def _is_good_news(turn: Turn, message: str) -> bool:
    # Feeling unusually good can be part of the problem when moods swing, so that is not celebrated here.
    return (not turn.severe and turn.condition != "bipolar" and not turn.symptoms and not turn.risk_behaviors
            and (turn.sentiment_score is None or turn.sentiment_score >= 0)
            and says_good_news(message))


def _choose(turn: Turn, message: str, crisis: CrisisResult, felt: Set[str]) -> Tuple[str, Optional[str]]:
    """The situation (a key of _TEXTS) and the id of the exercise that fits it, if any."""
    if crisis.medical_caution or _CHEST.search(message) or any("chest" in s for s in turn.symptoms):
        return "chest", None
    topic = find_topic(message, turn.risk_behaviors, bereaved=crisis.kind == "BEREAVEMENT")
    if topic:
        return topic, None
    if not turn.severe and _THANKS.fullmatch(message):
        return "thanks", None
    if crisis.level == "SAFE" and _is_good_news(turn, message):
        return "good_news", None
    if turn.intent == "questionnaire":
        return "questionnaire", None

    physical = bool(felt & {"body", "unsteady"})
    if turn.condition == "bipolar":
        return "mood_swings", "steady_routine"
    if turn.condition == "personality disorder" and turn.severity in ("moderate", "severe"):
        return "strong_feelings", "stop_skill" if physical else "tipp_skills"
    if turn.condition == "anxiety" and not turn.severe:
        if "reassurance seeking" in turn.patterns and not physical:
            return "uncertainty", "waiting_with_uncertainty"
        if "avoidance" in turn.patterns and "unsteady" not in felt and not _GOOD_REASON_TO_AVOID.search(message):
            return "avoidance", "small_steps"
        if "second flash" in turn.patterns:
            return "what_if", "second_flash"
    in_low_mood = turn.condition == "depression" and felt & {"low", "self-critical", "sad"}
    if "overusing techniques" in turn.patterns and not turn.severe:
        return "techniques", None
    if physical and not in_low_mood:  # deep breaths can make dizziness worse
        return "body", "54321_grounding" if "unsteady" in felt else "physiological_sigh"
    if "numb" in felt:
        return "numb", "54321_grounding"
    if turn.condition == "depression":
        needs_little = turn.severe or "low" in felt or turn.polyvagal_state == "dorsal vagal"
        return "low", "behavioral_activation" if needs_little else "thought_record"
    if "anger" in felt:
        return "anger", "stop_skill"
    if "sleep" in felt:
        return "sleep", "478_breathing"
    if turn.condition == "anxiety":
        return "worry", "54321_grounding" if turn.severe else "cognitive_reframing"
    if turn.condition == "stress":
        return "pressure", "54321_grounding" if turn.severe else "sort_the_load"
    if "low" in felt:
        return "low", "behavioral_activation"
    if felt & {"self-critical", "sad"}:
        return "low", "thought_record"
    if "anxious" in felt and not turn.severe:
        return "worry", "cognitive_reframing"
    if turn.severe:
        return "heavy", "54321_grounding"
    if crisis.kind == "HOPELESS":
        return "heavy", None
    if turn.intent in ("help seeking", "reassurance seeking"):
        return "question", None
    if turn.sentiment_score is not None and turn.sentiment_score <= -0.3:
        return "hard", None
    return ("listening" if message else "check_in"), None


def _least_recent(options: List[str], history: List[HistoryMessage]) -> str:
    said = [m.content for m in history if m.role == "assistant"]
    return min(options, key=lambda text: max((i for i, old in enumerate(said) if text.split("\n\n")[0] in old), default=-1))


def choose_reply(turn: Turn) -> Reply:
    message = plain(turn.patient_message)
    felt, felt_words = _felt(turn)
    situation, exercise_id = _choose(turn, message, check_text(turn.patient_message), felt)

    notes = []
    if situation == "chest":
        notes.append(medical_caution_text())
    elif felt & {"body", "unsteady"} and situation != "medical":
        notes.append(_BODY_NOTE.format(felt=felt_words))
    if turn.severe:
        notes.append(_SEVERE_NOTE)

    exercise = EXERCISES.get(exercise_id or "")
    text = _least_recent([t.format(felt=felt_words) for t in _TEXTS[situation]], turn.conversation_history)
    # A question at the end of the text stays at the very end, after the notes.
    main_part, _, question = text.rpartition("\n\n") if text.endswith("?") else (text, "", "")
    parts = [main_part, *notes]
    if exercise:
        parts.append("There is a short exercise with this message, if you would like to try it. You can stop at any time.")
    parts.append(question)
    return Reply(
        situation=situation,
        text="\n\n".join(p for p in parts if p),
        framework=exercise["framework"] if exercise else "Everyday support",
        exercise=exercise,
        video=video_for(exercise_id) if turn.condition == "anxiety" and not turn.severe else None,
        needed_notes=notes,
        fixed_text=situation in ("chest", "medical", "danger", "grief", "eating"),
    )
