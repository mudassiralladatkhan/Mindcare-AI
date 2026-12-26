"""Topics that need their own careful answer from the very first message: violence, grief, eating, medical questions.

The gateway uses this at every stage of a chat, also when the replies service is down. The replies service uses it too.
All patterns are matched against plain_text.plain(text): lower case, no apostrophes, "cant" for "cannot".
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

_MEDICAL = re.compile(
    r"\b(?:blood pressure|bp|blood sugar|sugar level|oxygen level|coughing blood|blood in my)\b"
    r"|\b(?:i|ive|just|keep|have) (?:\w+ )?(?:fainted|fainting|passed out|blacked out)\b"
    r"|\bnumb (?:\w+ )?(?:arm|leg|hand|finger|foot|feet|face|side)"
    r"|\b(?<!other )(?:arms?|legs?|hands?|fingers|foot|feet|face|side) (?:\w+ ){0,3}numb\b")
_PERSON = (r"(?:he|she|they|father|dad|papa|mother|mom|mum|mummy|parents|brother|sister|husband|wife|boyfriend|girlfriend|partner"
           r"|ex|uncle|aunt|teacher|roommate|seniors?|boss|someone|stepfather|stepmother)")
_VIOLENCE = re.compile(
    rf"\b{_PERSON} (?:\w+ ){{0,2}}(?:hits?|hitting|beats?|beating|slaps?|slapped|punche[sd]|kicks|kicked|chokes?|choked|abuse[sd]?|abusing"
    r"|threatens?|threatened|threatening|rapes?|raped|molest(?:s|ed)|stalks|stalking) me\b"
    r"(?! (?:at|in) (?:\w+ )?(?:cards?|chess|ludo|carrom|cricket|football|badminton|games?|race|match)\b)"
    rf"|\b{_PERSON} (?:is|are|was) (?:\w+ )?(?:abusive|violent)\b"
    r"|\babusive (?:relationship|marriage|home|family|father|mother|husband|wife|partner)\b"
    r"|\btouch(?:es|ed) me (?:inappropriately|sexually|without)\b"
    r"|\b(?:im|ive been|was|got|being|getting|i was) (?:\w+ )?(?:raped|molested|abused|assaulted|stalked|beaten|ragged)\b"
    r"|\b(?:scared|afraid) (?:to go|of going) home\b")
_GRIEF = re.compile(
    r"\bmy (?:(?!phone|laptop|battery|car|bike|computer|internet|wifi|motivation|interest|hope)\w+ ){1,3}(?:died|is dead)\b|\bpassed away\b|\bfuneral\b"
    r"|\bdeath of my\b|\blost my (?:father|dad|papa|mother|mom|mum|brother|sister|son|daughter|baby|husband|wife|uncle|aunt|grand\w+|dog|cat)\b")
_EATING = re.compile(
    r"\bavoid(?:ing)? (?:eating|food)|\bskip(?:ping)? meals|\bstopped eating|\bnot eating\b(?! (?:junk|sugar|meat|out))|\b(?:havent|hardly|barely) (?:eaten|eat|eating)"
    r"|\bstarving myself|\bfeel (?:so |too )?fat\b|\bmake myself (?:sick|vomit|throw up)|\bpurg(?:e|ing)\b")
_GOOD_NEWS = re.compile(
    r"\b(?:had|having|was|been|its) (?:such )?(?:a |an )?(?:\w+ ){0,2}(?:good|great|nice|lovely|amazing|wonderful|better) (?:day|week|time|sleep)\b"
    r"|\bfeel(?:ing)? (?:much |so |really |a bit |a little |very )*(?:better|good|great|happy|calmer|calm|proud|relieved)\b"
    r"|\bim (?:so |really |very )*(?:happy|proud|excited|relieved)\b|\bi (?:finally )?passed\b|\bgood news\b")
_NOT_ONLY_GOOD = re.compile(
    r"\b(?:but|however|although|though|except|not|never|no longer|dont|cant|didnt|wasnt|isnt|havent|wont|wish|used to|if only|hope|want"
    r"|pretend\w*|pain|sad|alone|lonely|heavy|cry\w*|hurt\w*|left me|smile all|people think|until|unless|nobody|when will|everyone else)\b")

# Every answer names a way to get help and offers no exercise. An outside AI never writes these.
SENSITIVE_TEXTS: Dict[str, List[str]] = {
    "medical": [
        "I can't judge physical symptoms or readings, and I don't want to guess about your health.\n\n"
        "If it is strong, came on suddenly or is getting worse, or if you also have chest pain, trouble breathing, confusion or weakness, "
        "please call **112** or go to the nearest hospital now. Otherwise, please contact a doctor today."],
    "danger": [
        "I'm so sorry. Nobody has the right to hurt or threaten you, and it is not your fault.\n\n"
        "If you are in danger now, call **112**. You do not have to go anywhere, or stay anywhere, that is not safe. "
        "If you can, tell someone you trust, such as a relative, a teacher or a counsellor. "
        "**Tele-MANAS on 14416** is free, day and night, if you want to talk it through with a trained person.\n\nAre you somewhere safe right now?"],
    "grief": [
        "I'm so sorry for your loss. There is no right way to feel after losing someone, and nothing you need to fix today.\n\n"
        "If you would like to, tell me a little about them.",
        "I'm so sorry. Missing someone can come in waves, and it can take a long time.\n\nIs there someone you can share this with today?"],
    "eating": [
        "Thank you for trusting me with this. Worries about food, eating or your body can take up a lot of space, and you deserve support with them.\n\n"
        "Going without food can harm your body, so please talk to a doctor or a counsellor about what is happening, "
        "and see a doctor today if you feel faint or very weak.\n\nIs there someone who could go with you?"],
}


def find_topic(message: str, warning_signs: List[str], bereaved: bool = False) -> Optional[str]:
    """A key of SENSITIVE_TEXTS, or None. The order matters: the body and safety come first."""
    if _MEDICAL.search(message):
        return "medical"
    if _VIOLENCE.search(message):
        return "danger"
    if bereaved or _GRIEF.search(message):
        return "grief"
    signs = [sign.replace("_", " ").lower() for sign in warning_signs]
    if _EATING.search(message) or any("eating" in sign and "overeating" not in sign for sign in signs):
        return "eating"
    return None


def says_good_news(message: str) -> bool:
    """True only for words that clearly say so. A positive sentiment score is not enough: "friend" and "heart" raise it."""
    return bool(_GOOD_NEWS.search(message)) and not _NOT_ONLY_GOOD.search(message)
