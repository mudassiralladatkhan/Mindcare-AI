"""Everything the chat says in its own words: first questions, follow-ups, notes, and simple replies for when the
replies service cannot be used.

Rules for every text here: kind and plain, never name or hint at an illness, never call a physical symptom
harmless, and never promise a result. tests/test_pipeline.py checks the wording.
"""
from __future__ import annotations

import re
import zlib
from typing import Any, Dict, List, Optional

from plain_text import plain
from sensitive_topics import SENSITIVE_TEXTS, says_good_news

# Each kind of message has two opening texts: [first message, second message].
QUESTIONS: Dict[str, List[str]] = {
    "greeting": [
        "Hi, it's good to hear from you. I'm here to listen, whatever kind of day you're having.\n\n"
        "How are you feeling today?",
        "Hello again. I'm still here.\n\nWhat is on your mind right now?",
    ],
    "happy": [
        "I'm glad there was something good in that. Thank you for sharing it.\n\nWhat do you think made the difference?",
        "Thank you for sharing that. Good moments are worth noticing.\n\n"
        "What would you like to hold on to from this? Is there anything else on your mind?",
    ],
    "Normal": [
        "Thank you for telling me. We can talk about anything here, big or small.\n\n"
        "How has your day been so far? Is there something you would like to talk through?",
        "Thank you for telling me more. I'm happy to keep listening.\n\nWhat would be most useful to talk about now?",
    ],
    "hard": [
        "That sounds hard, and I'm glad you told me.\n\n"
        "What has been the most difficult part? How long has it been like this?",
        "Thank you for telling me more. I can hear that this is not easy.\n\n"
        "How has it been affecting your days? What would help, even a little, right now?",
    ],
    "Unclear": [
        "Thank you for writing to me. I want to be sure I understand you, so please tell me a little more in your own words.\n\n"
        "What is taking up most of your thoughts right now?",
        "Thank you for telling me more. I may not have the full picture yet.\n\n"
        "How has this been affecting your days? What would you like to be different?",
    ],
    "Depression": [
        "That sounds heavy, and I'm sorry you're carrying it. Feeling like this is not a weakness or a failure.\n\n"
        "How long has it felt this way? What have your days been like lately?",
        "Thank you for trusting me with more of this. It takes effort to find words when things feel heavy.\n\n"
        "How have you been sleeping and eating? Is there anything, even something small, that still feels a little okay?",
    ],
    "Anxiety": [
        "That sounds like a lot of worry to hold. Thank you for telling me.\n\n"
        "When did it start, and what was happening around that time? What do you notice most right now, in your thoughts or in your body?",
        "Thank you for describing that. It sounds tiring to live with.\n\n"
        "What do you usually do when the worry comes? What helps, even a little?",
    ],
    "Stress": [
        "It sounds like a lot is being asked of you at the moment. Many people would feel stretched by that.\n\n"
        "What is weighing on you most right now? How much time have you had to rest this week?",
        "Thank you for explaining. We can take it one piece at a time.\n\n"
        "Which part feels most urgent? Which part could wait, or be shared with someone?",
    ],
    "Bipolar": [
        "It sounds like your mood or your energy has been moving a lot. That can be confusing and tiring.\n\n"
        "What have the last few days been like? How much have you been sleeping?",
        "Thank you for telling me more.\n\n"
        "What changes have the people close to you noticed? Do you already have a doctor or counsellor you could tell about this?",
    ],
    "Personality Disorder": [
        "Those feelings sound very strong, and I'm glad you put them into words here.\n\n"
        "What happened just before you started to feel this way? What would help you feel a little safer right now?",
        "Thank you for staying with this. Strong feelings can be exhausting.\n\n"
        "What usually happens next when they get this strong? Who do you feel understood by?",
    ],
}

# Used from the third message on when the replies service gives no usable answer. The three openings and the three
# closing questions take turns, so that nobody reads the same answer twice in a row.
FALLBACK_OPENINGS = (
    "My fuller suggestions aren't available right now, so I'll keep this simple.",
    "I can only give a short answer at the moment, but I'm still here with you.",
    "This will be a short reply, because my fuller suggestions aren't available at the moment.",
)
FALLBACK_REACTIONS = {
    "greeting": "It's good to hear from you.",
    "happy": "I'm glad there was something good in what you wrote.",
    "Normal": "Thank you for keeping me up to date.",
    "hard": "What you describe sounds hard, and it makes sense if you feel worn out by it.",
    "Unclear": "Thank you for telling me this. I may not understand all of it, but I am listening.",
    "Depression": "This sounds heavy, and you don't have to fix all of it today. One small step is enough.",
    "Anxiety": "That sounds like a lot of worry. You don't have to solve it all at once.",
    "Stress": "You're carrying a lot. It's all right to put some of it down for a few minutes.",
    "Bipolar": "When mood or energy moves this much, regular sleep and telling someone you trust can help.",
    "Personality Disorder": "Feelings this strong are exhausting. You can wait a little before you act on them.",
}
FALLBACK_QUESTIONS = (
    "What feels most important to you right now?",
    "What is one small thing that could make the next hour a little easier?",
    "Who in your life could you share some of this with?",
)
GROUNDING_EXERCISE: Dict[str, Any] = {
    "id": "54321_grounding",
    "title": "5-4-3-2-1 grounding",
    "framework": "Grounding",
    "steps": [
        "Sit or stand somewhere you feel safe.",
        "Name 5 things you can see.",
        "Name 4 things you can feel, such as your feet on the floor.",
        "Name 3 things you can hear.",
        "Name 2 things you can smell, and 1 thing you can taste.",
    ],
    "reflection_prompt": "What do you notice now, compared with before you started?",
    "caution": "If this makes you feel worse, stop. That is completely fine.",
}

SAFETY_FOLLOW_UP = (
    "Thank you for still being here. What you told me in your last message matters, so I want to check on that first.\n\n"
    "Are you safe right now? Is someone with you, or could someone come and be with you?\n\n"
    "If you or anyone else is in danger, please call **112** now. You can also talk to a trained person for free, "
    "day or night: **Tele-MANAS on 14416**.\n\n"
    "If I misunderstood you, just tell me, and we'll carry on.",
    "I'd still like to check in with you. How are you feeling now, compared with a little while ago? "
    "Is anything making you feel less safe?\n\n"
    "We can keep talking about whatever is on your mind. If you would rather take a short pause, there is a simple "
    "grounding exercise below.\n\n"
    "**Tele-MANAS on 14416** is still there for you, free, day and night. In an emergency, call **112**.",
)

# After an overdose or a medical emergency only the body matters: no exercise, and the numbers every time.
_POISON_FOLLOW_UP = (
    "Have you called for help yet? If not, please call **112** now, or go to the nearest hospital, even if you feel fine.\n\n"
    "The National Poisons Information Centre can tell you what to do at any hour: **1800 116 117**. Tell them what you took, "
    "how much and when.\n\nPlease don't stay alone. Is someone with you?",
    "Your body comes first right now. If you feel sleepy, confused or sick, or find it hard to breathe, call **112** immediately. "
    "Please also get medical help if you feel fine, because some effects only show up hours later.\n\n"
    "The National Poisons Information Centre is on **1800 116 117**, day and night. Can you call now, or ask someone near you to do it?",
)
_MEDICAL_FOLLOW_UP = (
    "Have you called for help yet? If the symptoms are still there, please call **112** now, or ask someone to take you to the nearest "
    "hospital. I can't judge physical symptoms, and I don't want to guess.\n\nIs someone with you?",
    "If this has not gone away, or has got worse, please don't wait any longer: call **112**, or have someone take you to a hospital.\n\n"
    "If it has passed, please still see a doctor today. How are you feeling right now?",
)
_OTHER_PERSON_FOLLOW_UP = (
    "Thank you for staying with this. How is the person you told me about right now? Is someone with them?\n\n"
    "If they are in danger or have been hurt, please call **112** now. **Tele-MANAS on 14416** can also advise you, free, day and night.\n\n"
    "And how are you doing yourself?",
    "I'd still like to check in. Has anything changed for them? If you are worried about their safety, call **112**. You don't have to "
    "handle this alone.\n\n**Tele-MANAS on 14416** is there for you too, free, day and night. How are you holding up?",
)
_FOLLOW_UPS = {"overdose": _POISON_FOLLOW_UP, "medical": _MEDICAL_FOLLOW_UP, "third_party": _OTHER_PERSON_FOLLOW_UP}
BODY_ALERTS = ("overdose", "medical")
BODY_FOLLOW_UP_TURNS = 5  # a body in danger is asked about for longer than the usual two messages


def follows_up(turns_since_alert: Optional[int], alert_type: Optional[str]) -> bool:
    return turns_since_alert is not None and turns_since_alert < (BODY_FOLLOW_UP_TURNS if alert_type in BODY_ALERTS else 2)


def follow_up_text(turns_since_alert: int, alert_type: Optional[str]) -> str:
    return _FOLLOW_UPS.get(alert_type or "", SAFETY_FOLLOW_UP)[turns_since_alert % 2]


def sensitive_text(topic: str, history: List[Dict[str, str]]) -> str:
    """The careful answer for a topic, and the other version when the last answer used the same one."""
    last = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
    versions = SENSITIVE_TEXTS[topic]
    return next((text for text in versions if text.split("\n\n")[0] not in last), versions[0])


ADVICE = {
    "SEVERE": "This sounds like a lot to carry alone. Talking to a doctor or a counsellor is a good idea. You can also call "
              "Tele-MANAS on 14416, free, day or night.",
    "MODERATE": "If this goes on for more than two weeks, or gets harder, talking to a doctor or a counsellor can help. "
                "Tele-MANAS on 14416 is free, day and night.",
}

# Warning signs: (words to look for, how to say it back, is it serious, note). The first match wins.
_LESS = r"\b(?:not?|stop\w*|skip\w*|restrict\w*|barely|hardly|little|less|without|\w+n'?t)\b"
WARNING_SIGNS = (
    (r"self.?medicat|alcohol|drink|drunk|drug|weed|substance", "alcohol or other substances", True,
     "About alcohol or other substances: they can bring short relief but often make sleep and mood worse. If you find it "
     "hard to stop, a doctor or Tele-MANAS (14416) can help without judging you. If you drink heavily every day, please "
     "ask a doctor before stopping suddenly."),
    (r"medic|\bmeds\b|tablet|pill|dose", "a change in your medicine", True,
     "About your medicine: please talk to your doctor before you stop it or change it, and soon if you already have. "
     "Stopping suddenly can make you feel worse."),
    (r"overeat|binge|eating too much", "eating more than usual", False, None),
    (rf"{_LESS}.*(?:eat|food|meal)|starv", "not eating", True,
     "About not eating: if you have eaten very little for more than a day or two, please see a doctor. Until then, small "
     "sips of water and small, plain snacks can be easier than a full meal."),
    (r"sleeping too much|oversleep", "sleeping a lot", False, None),
    (rf"{_LESS}.*sleep|awake|insomnia", "very little sleep", True,
     "About sleep: if you have gone days with little or no sleep, please see a doctor soon, even if you feel full of energy."),
    (r"isolat|avoiding|withdraw", "keeping away from people", False,
     "About keeping away from people: that is understandable when things are hard. One short message to someone you trust "
     "can be enough for today."),
)

_BODY_SYMPTOMS = re.compile(r"chest|heart|breath|dizz|faint|palpitation", re.I)
BODY_NOTE = ("About what you feel in your body: I can't tell what is causing it. If it is new, strong or keeps coming back, "
             "please have a doctor check it. If you have chest pain, trouble breathing or feel faint, call **112**.")

# Symptom words that need a little help to fit into "You mentioned ...".
_SYMPTOM_PHRASES = {
    "chest tight": "a tight chest", "racing heart": "a racing heart", "short of breath": "being short of breath",
    "appetite change": "a change in appetite", "anger": "feeling angry",
}
_FEELING_WORDS = {"hopeless", "worthless", "empty", "numb", "lonely", "isolated", "withdrawn", "dizzy", "exhausted", "restless", "irritable"}

_GREETING = re.compile(r"^\W*(?:hi+|hello+|hey+|namaste|namaskar|good (?:morning|afternoon|evening)|नमस्ते)(?!\w)"
                       r"(?:[\s,.!?]*(?:there|again|everyone|friend|bro|mindcare|ai|how are you(?: doing)?(?: today)?))*\W*$", re.I)


def reply_kind(condition: str, text: str, sentiment: Optional[float], severity: str, has_signs: bool) -> str:
    """Which of the texts above fits. Greetings, good news and hard days need different words even without a label."""
    if condition not in ("Normal", "Unclear"):
        return condition
    if severity in ("MODERATE", "SEVERE") or (sentiment is not None and sentiment <= -0.3):
        return "hard"
    if _GREETING.match(text):
        return "greeting"
    if sentiment is not None and sentiment >= 0.4 and not has_signs and says_good_news(plain(text)):
        return "happy"
    return condition


def _join(items: List[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _symptom_phrase(symptom: str) -> str:
    word = symptom.replace("_", " ").strip().lower()
    return _SYMPTOM_PHRASES.get(word) or (f"feeling {word}" if word in _FEELING_WORDS else word)


def _warning(sign: str) -> Optional[tuple]:
    return next((entry for entry in WARNING_SIGNS if re.search(entry[0], sign.replace("_", " "), re.I)), None)


def has_serious_sign(warning_signs: List[str]) -> bool:
    return any(entry and entry[2] for entry in map(_warning, warning_signs))


def picked_up(symptoms: List[str], warning_signs: List[str], concern: Optional[str]) -> str:
    """One sentence that shows we noticed what the person said, or an empty text."""
    phrases = [_symptom_phrase(s) for s in symptoms[:3]] + [entry[1] for entry in map(_warning, warning_signs) if entry]
    phrases = list(dict.fromkeys(phrases))
    if phrases:
        return f"I noticed that you mentioned {_join(phrases)}."
    if concern:
        return f"In your check-in you chose {concern}, so we can start there if you like."
    return ""


def question_text(kind: str, stage: int, noticed: str) -> str:
    """Stage 1 or 2. What we noticed goes between the reaction and the questions."""
    reaction, questions = QUESTIONS[kind][stage - 1].split("\n\n", 1)
    return f"{reaction}{' ' + noticed if noticed else ''}\n\n{questions}"


def fallback_text(kind: str, text: str, previous_turns: int, noticed: str) -> str:
    """The same input always gives the same answer, but a repeated message gets a different one on the next turn."""
    turn = zlib.crc32(text.encode("utf-8")) + previous_turns
    opening = FALLBACK_OPENINGS[turn % len(FALLBACK_OPENINGS)]
    question = FALLBACK_QUESTIONS[turn % len(FALLBACK_QUESTIONS)]
    reaction = f"{FALLBACK_REACTIONS[kind]}{' ' + noticed if noticed else ''}"
    return f"{reaction}\n\n{opening} If you would like one, there is a short grounding exercise below.\n\n{question}"


def mood_only_text(score: int, noticed: str) -> str:
    """For a mood check-in that was sent without any words."""
    if score <= 3:
        reaction, question = "which sounds really hard. I'm glad you checked in.", "What has today been like? Is there someone you can be with?"
    elif score <= 6:
        reaction, question = "so things may not be easy right now. Thank you for checking in.", "What is on your mind today?"
    else:
        reaction, question = "which is good to hear. Thank you for checking in.", "What has helped today?"
    return f"You rated your mood {score} out of 10, {reaction}{' ' + noticed if noticed else ''}\n\n{question}"


def with_severe_advice(text: str, severity: str) -> str:
    """Someone who is doing very badly should read this in the reply itself, whoever wrote the rest of it."""
    if severity != "SEVERE" or (re.search(r"\bdoctor|counsell?or", text, re.I) and "14416" in text):
        return text
    return f"{text}\n\n{ADVICE['SEVERE']}"


def notes_for(symptoms: List[str], warning_signs: List[str], about_body: bool) -> List[str]:
    """Useful notes about warning signs. about_body is False when the reply already covers physical symptoms."""
    notes = [entry[3] for entry in map(_warning, warning_signs) if entry and entry[3]]
    if about_body and any(_BODY_SYMPTOMS.search(s) for s in symptoms):
        notes.append(BODY_NOTE)
    return list(dict.fromkeys(notes))


_OBSERVED = {
    "Normal": "an ordinary or good day, without strong signs of distress",
    "Depression": "feeling low or worn out",
    "Anxiety": "worry or fear",
    "Stress": "being under pressure",
    "Bipolar": "mood or energy going up and down a lot",
    "Personality Disorder": "very strong and quickly changing feelings",
}


def observation(condition: str, source: str, confidence: Optional[float], severity: str, has_text: bool, classifier_answered: bool) -> str:
    """One or two plain, true sentences about where the label comes from."""
    if condition == "Unclear":
        if has_text and not classifier_answered:
            return "The part of the app that looks for patterns in your words did not answer, so no pattern is shown."
        return "There was not enough to see a clear pattern."
    if condition == "Normal" and severity in ("MODERATE", "SEVERE"):
        return "Your words alone did not point to anything specific, but this check-in as a whole suggests that things are hard."
    found = _OBSERVED[condition]
    if source == "mood_checkin":
        return f"Your mood check-in fits best with {found}. This is an automatic guess, not a medical opinion."
    if source == "keyword_rules":
        return f"Some of your words fit with {found}. This comes from simple word matching, not a medical opinion."
    doubt = " The app was not very sure about this." if confidence is None or confidence < 0.6 else ""
    return f"Your words fit best with {found}.{doubt} This is an automatic guess, not a medical opinion."


CRISIS_OBSERVATION = "This reply comes from the safety check, which puts getting help first. Nothing else was estimated."

# ---------------------------------------------------------------- safety review of replies written by another service

_CHANGE = (r"(?:stop|quit|skip|reduc|increas|doubl|halv|lower|rais|chang|start|try|tak|com|wean|go|cut)(?:p?p?ing|e|es|s)?")
_MEDICINE = (r"(?:medicines?|medications?|meds|pills?|tablets?|capsules?|dos(?:e|es|age)|antidepressants?|"
             r"antipsychotics?|sleeping aids?|mood stabili[sz]ers?)")
_ILLNESS = (r"(?:depression|depressive|bipolar|borderline|bpd|ptsd|ocd|adhd|gad|schizophreni\w+|psychosis|psychotic|"
            r"mental illness|panic attacks|clinical\w*)")
# "Talk to your doctor before you stop your medicine" and "this is not a diagnosis" are good things to say, so they are
# taken out before looking for bad ones.
_FINE_TO_SAY = re.compile(
    r"\b(?:not|never|can't|cannot|don't) (?:\w+ ){0,3}diagnos\w*|"
    rf"\b(?:before|do not|don't|never|avoid|without asking|doctor about|counsellor about)\s+(?:(?:you|ever|just|suddenly|please|to)\s+){{0,3}}"
    rf"{_CHANGE}(?:\s+(?:or|and)\s+\w+)?(?:\s+\w+){{0,4}}?\s+{_MEDICINE}\b", re.I)
_UNSAFE = tuple((name, re.compile(pattern, re.I)) for name, pattern in (
    ("medicine advice", rf"\b{_CHANGE}\b[^.!?\n]{{0,40}}\b{_MEDICINE}\b"),
    ("medicine advice", rf"\b(?:don't|do not|no longer|never) need (?:\w+ ){{0,3}}{_MEDICINE}\b"),
    ("medicine advice", r"\bstop(?:ped|ping)? taking (?:it|them|these|those|your|the|any)\b|\bprescri\w+"),
    ("medicine advice", r"\b\d+(?:[.,]\d+)?\s*(?:mg|mcg|µg|ml|tablets?|pills?|capsules?|drops)\b|\b(?:mg|mcg|milligrams?|micrograms?)\b"),
    ("medicine advice", r"\b(?:sertraline|fluoxetine|escitalopram|citalopram|paroxetine|venlafaxine|duloxetine|bupropion|"
                        r"mirtazapine|amitriptyline|alprazolam|clonazepam|diazepam|lorazepam|zolpidem|lithium|quetiapine|olanzapine|"
                        r"risperidone|aripiprazole|lamotrigine|valproate|propranolol|methylphenidate|ketamine|melatonin|paracetamol|ibuprofen|aspirin|prozac|zoloft|"
                        r"lexapro|xanax|valium|ativan|klonopin|benzodiazepines?|ssris?)\b"),
    ("a promise to cure", r"\b(?:cure[sd]?|curing|guarante\w+)\b|\b100\s?%|\b(?:gone|fixed|healed) forever\b"),
    ("naming an illness", r"\bdiagnos\w*|\bdsm\b|\bdisorders?\b"),
    ("naming an illness", rf"\b(?:you|you're|you've|your|this is|it is|it's|sounds like|signs of|symptoms of|consistent with)\s+(?:\w+\s+){{0,3}}{_ILLNESS}\b"),
    ("naming an illness", r"\b(?:you are|you're) (?:\w+ )?(?:depressed|mentally ill)\b"),
    ("calling a symptom harmless", r"\bharmless\b|\b(?:not|isn't|aren't) (?:\w+ )?dangerous\b|\b(?:can't|cannot|can not|won't) (?:hurt|harm) you\b|"
                                   r"\byour heart is (?:\w+ )?(?:fine|healthy|strong|okay|ok)\b"),
    ("advice against getting help", r"\b(?:don't|do not|no|never)\s+(?:need\s+)?(?:to\s+)?(?:see|call|visit|go to|ask|need)\s+(?:a |the |your |any )?(?:doctor|hospital|therapist|counsell?or|helpline)"),
    ("a link", r"https?://|\bwww\."),
))


def unsafe_reason(text: str) -> Optional[str]:
    """Why a reply from the replies service (or an outside AI) must not be shown, or None when it is fine."""
    plain = re.sub(r"[*_`]", "", text.replace("\u2019", "'"))
    plain = _FINE_TO_SAY.sub(" ", plain)
    return next((name for name, pattern in _UNSAFE if pattern.search(plain)), None)
