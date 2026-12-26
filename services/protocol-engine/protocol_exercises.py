"""The exercises a reply can offer, and the optional video searches that go with a few of them.

Steps have no numbers and no links: the page draws them from these fields. Anything that could harm someone
with a health problem (cold water, breath holding, fast movement, muscle tensing) needs a caution.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional
from urllib.parse import quote_plus

FRAMEWORKS = {
    "CBT": "Ideas from cognitive behavioural therapy: looking at thoughts from another side, and taking small, doable steps.",
    "DBT": "Ideas from dialectical behaviour therapy: getting through a very strong feeling without making things worse.",
    "Breathing": "Slow breathing with a long breath out, which many people find calming.",
    "Grounding": "Using the senses to bring attention back to the present moment.",
    "Everyday support": "Listening, planning and steady daily habits.",
}


def _exercise(title: str, framework: str, steps: list, reflection_prompt: str, caution: Optional[str] = None) -> Dict[str, Any]:
    return {"title": title, "framework": framework, "steps": steps, "reflection_prompt": reflection_prompt, "caution": caution}


_EXERCISES = {
    "thought_record": _exercise(
        "Look at a thought from both sides", "CBT",
        ["Write down what happened, in one sentence.",
         "Write down the thought that hurt the most.",
         "List the facts that support the thought.",
         "List the facts that do not fit with it.",
         "Write a fairer version, the way you would say it to a friend."],
        "What would you say to a friend who had this thought?"),
    "behavioral_activation": _exercise(
        "One very small step", "CBT",
        ["Pick something that takes less than two minutes, such as opening a window, drinking some water or sending a short hello to someone.",
         "Do only that. You do not need to feel ready first.",
         "Notice that you did it. It counts, however small it was.",
         "Stop there, or pick one more small thing if you want to."],
        "What is one small thing you could do in the next few minutes?"),
    "cognitive_reframing": _exercise(
        "Worst, best and most likely", "CBT",
        ["Write down what you are worried will happen.",
         "Write down the worst way it could go, and the best way.",
         "Write down what is most likely, going by what has happened before.",
         "Write down one thing you could do, or one person you could ask, if it does go badly."],
        "Now that you have written all three down, which one seems most likely?"),
    "waiting_with_uncertainty": _exercise(
        "Make room for not knowing", "CBT",
        ["Say to yourself: \"I want to be completely sure, and right now I can't be.\"",
         "If this is a worry you have already had answered, wait five minutes before you ask or search again.",
         "While you wait, do something ordinary with your hands, like washing a cup.",
         "When the time is up, notice whether the urge is stronger, weaker or the same."],
        "What was it like to wait a little?",
        "Only for worries that come back after they have been answered. Do not wait with a new or strong physical symptom: "
        "see a doctor, or call 112 if it feels like an emergency."),
    "second_flash": _exercise(
        "Separate the feeling from the \"what if\"", "CBT",
        ["Name the first thing you noticed, for example: \"I suddenly felt afraid.\"",
         "Name the \"what if\" thought that came right after it.",
         "Tell yourself: \"That is a thought about what might happen. It is not happening now.\"",
         "Breathe out slowly, and look at one thing near you. You can move somewhere quieter if you want to."],
        "Which came first this time, the feeling or the \"what if\" thought?",
        "If a physical symptom is new, strong or different from usual, get medical advice first."),
    "small_steps": _exercise(
        "Go back in small steps", "CBT",
        ["Choose something that matters to you, that is safe, and that anxiety has been keeping you away from.",
         "Break it into five or six small steps, from easiest to hardest.",
         "Try only the easiest step. Some anxiety is expected, and you can stop whenever you need to.",
         "Repeat that step on other days until it feels easier, then try the next one.",
         "If you can, plan the steps together with a therapist or counsellor."],
        "What would the very easiest step look like?",
        "This works best with a therapist's help. Never use it for people or places that are not safe for you, "
        "and always keep any medicine, inhaler or medical plan that a doctor gave you."),
    "sort_the_load": _exercise(
        "Sort out what is on your plate", "Everyday support",
        ["Write down everything that is pressing on you, in any order.",
         "Mark the things you can do something about this week.",
         "Choose one of them and write down its first small step.",
         "Work on that step for ten minutes, then take a real break.",
         "For the things you cannot change alone, write down one person you could ask."],
        "Which item on the list would bring the most relief if it moved forward a little?"),
    "steady_routine": _exercise(
        "Keep today steady", "Everyday support",
        ["Choose a time to go to bed and a time to get up, and keep to them as well as you can.",
         "Eat something at your usual meal times.",
         "Leave big decisions and big purchases for another day, or talk them over with someone you trust first.",
         "Write down your sleep and your mood in a few words, so that you can show your doctor."],
        "Which part of your day would be easiest to keep steady?"),
    "stop_skill": _exercise(
        "STOP: a pause before you act", "DBT",
        ["Stop. Do not say, send or do anything for a moment.",
         "Take a step back, or look away from the screen, and take one slow breath.",
         "Observe what you feel, and what is going on around you.",
         "Proceed with the choice you will be glad about tomorrow."],
        "What would you like to have done when you look back on this tomorrow?"),
    "tipp_skills": _exercise(
        "TIPP: for very strong feelings", "DBT",
        ["Temperature: hold something cold, or splash cool water on your face.",
         "Intense movement: walk fast or climb stairs for about a minute.",
         "Paced breathing: breathe in gently for 4 counts and out for 6, five times.",
         "Paired muscle relaxing: gently tense your hands for 5 seconds, then let go."],
        "Which of the four helped you the most, even a little?",
        "Leave out the cold water and the fast movement if you have a heart problem or low blood pressure, take heart medicine, "
        "have or had an eating disorder, are pregnant or feel physically unwell. Do not tense a part of your body that is injured. "
        "Ask a doctor if you are not sure."),
    "physiological_sigh": _exercise(
        "Two breaths in, one long breath out", "Breathing",
        ["Breathe in gently through your nose.",
         "At the top, take one more small sip of air.",
         "Let all the air out slowly through your mouth.",
         "Do this two or three times, then breathe normally."],
        "Do you notice any change in your shoulders or your breathing?",
        "If you feel dizzy or uncomfortable, stop and breathe normally."),
    "478_breathing": _exercise(
        "4-7-8 breathing", "Breathing",
        ["Breathe in quietly through your nose for 4 counts.",
         "Hold your breath gently for 7 counts, or for less if that is more comfortable.",
         "Breathe out slowly through your mouth for 8 counts.",
         "Do this up to four times, then breathe normally."],
        "How did the long breath out feel?",
        "Leave out the breath holding if you are pregnant or have a heart or lung problem, or if it is uncomfortable. "
        "Stop if you feel dizzy."),
    "54321_grounding": _exercise(
        "5-4-3-2-1: use your senses", "Grounding",
        ["Look for 5 things you can see.",
         "Find 4 things you can feel, such as your feet on the floor.",
         "Listen for 3 things you can hear.",
         "Notice 2 things you can smell.",
         "Notice 1 thing you can taste, or take a sip of water."],
        "What is one thing you noticed that you had not seen before?"),
}
EXERCISES: Dict[str, Dict[str, Any]] = {key: {"id": key, **value} for key, value in _EXERCISES.items()}

# These videos discuss the same idea as the exercise. Every other exercise has none, because a video that
# says "don't use techniques" next to a breathing exercise is only confusing.
_VIDEO_TOPICS = {
    "second_flash": "second flash",
    "waiting_with_uncertainty": "reassurance",
    "small_steps": "avoidance",
}


def find_exercise(name: str) -> Optional[Dict[str, Any]]:
    """Look an exercise up by id. Capitals, spaces and hyphens do not matter ("4-7-8 breathing")."""
    def plain(text: str) -> str:
        return re.sub(r"[^a-z0-9]", "", text.lower())
    return next((e for key, e in EXERCISES.items() if plain(key) == plain(name)), None)


def video_for(exercise_id: Optional[str]) -> Optional[Dict[str, str]]:
    topic = _VIDEO_TOPICS.get(exercise_id or "")
    if not topic:
        return None
    subject = f"the {topic}" if topic == "second flash" else topic
    return {
        "title": f"Videos about {subject} (ByeByePanic channel)",
        "channel": "ByeByePanic",
        "url": f"https://www.youtube.com/@byebyepanic/search?query={quote_plus(topic)}",
        "topic": topic,
        "note": "Optional. This opens a search on a YouTube channel that is not part of this app. "
                "The videos share one person's views. They are not medical advice or treatment.",
    }
