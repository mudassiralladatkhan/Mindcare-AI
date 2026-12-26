"""Word patterns for the language service.

Everything here looks for whole words and common word forms, in text prepared by plain(). Crisis wording is not
kept here on purpose: services/shared/crisis_rules.json is the only list of it.
"""
import re
import unicodedata
from typing import Dict, List, Optional

# --- Preparing the text --------------------------------------------------------------------------------------------

_REWRITE = [(re.compile(pattern), replacement) for pattern, replacement in (
    (r"['\u2018\u2019\u02bc\u0060\u00b4\u2032]", ""),  # all the apostrophes keyboards produce: "don't" -> "dont"
    (r"[\r\n\u0964]+", " . "),  # a new line ends a sentence, and so does the Hindi full stop
    (r"[\"\u201c\u201d*_~()\[\]/-]+", " "),
    (r"([a-z])\1{2,}", r"\1"),  # "soooo" -> "so"
    (r"\s+", " "),
    (r"\bcan ?not\b|\bcan t\b", "cant"),
    (r"\bwill not\b|\bwon t\b", "wont"),
    (r"\b(do|does|did|is|are|was|were|have|has|had|could|would|should) not\b", r"\1nt"),
    (r"\b(don|doesn|didn|isn|aren|wasn|weren|haven|hasn|hadn|couldn|wouldn|shouldn) t\b", r"\1t"),
    (r"\bi am\b|\bi m\b", "im"),
    (r"\bi have been\b|\bi ve been\b", "ive been"),
)]


def plain(text: str) -> str:
    """Lower case, no apostrophes, single spaces, and short forms written one way ("I do not" and "I don't" match)."""
    out = unicodedata.normalize("NFKC", text).lower()
    for pattern, replacement in _REWRITE:
        out = pattern.sub(replacement, out)
    return out.strip()


# --- Denials -------------------------------------------------------------------------------------------------------

_FILLER = (r"(?: (?:really|actually|even|ever|at all|currently|anymore|feel|feels|feeling|felt|have|having|had|get|getting|got|"
           r"been|being|be|experiencing|experience|suffering from|any|a|an|the|my|all|signs? of|of|kind of|im|i)){0,6}")
_DEGREE_FILLER = _FILLER.replace("really|", "really|so|very|that|such|too|more|much|as|")

# "I never felt so hopeless" and "I haven't been this sad" mean the opposite of a denial, so words such as "so" are
# only skipped after "not", "no" and similar.
_DENIED_BEFORE = re.compile(
    rf"\b(?:(?:not|no|dont|doesnt|didnt|isnt|arent|wasnt|werent|aint|without|zero|no longer){_DEGREE_FILLER}"
    rf"|(?:never|havent|hasnt|hadnt|wont|wouldnt|stopped){_FILLER}) $"
)
_DENIED_AFTER = re.compile(r"^(?: attacks?)?(?: (?:is|are|has|have|was|were|finally|completely|all|now|just))* "
                           r"(?:gone|went away|gone away|stopped|disappeared)\b"
                           r"|^(?: attacks?)? (?:is|are|has been|feels|got|gets|is getting|are getting)(?: (?:much|a bit|now))* better\b")
_NEGATIVE_WORD = re.compile(r"\b(?:not|no|never|nothing|nobody|without|hardly|barely|\w+nt)\b")
_CLAUSE_END = re.compile(r"[.!?;:,]|\b(?:and|or|nor|but|because|so|then|though|although|yet)\b")
# "no headache, nausea or dizziness" denies all three.
_JOINED_BY_OR = re.compile(rf"^,? (?:or|nor){_DEGREE_FILLER} $")
_JOINED_BY_COMMA = re.compile(r"^, $")
_OR_FOLLOWS = re.compile(r"^(?:, \w+(?: \w+)?)*,? (?:or|nor) ")


def _is_denied(text: str, start: int, end: int, last_denied_end: Optional[int]) -> bool:
    before, after = text[:start], text[end:]
    if _DENIED_AFTER.search(after):
        return True
    if last_denied_end is not None:
        between = text[last_denied_end:start]
        if _JOINED_BY_OR.search(between) or (_JOINED_BY_COMMA.search(between) and _OR_FOLLOWS.search(after)):
            return True
    found = _DENIED_BEFORE.search(before[-120:])
    if not found:
        return False
    clause = _CLAUSE_END.split(before[-120:][:found.start()])[-1]
    return not _NEGATIVE_WORD.search(clause)  # "I can't stop ..." and "not a day without ..." are not denials


def find(terms: Dict[str, "re.Pattern[str]"], text: str) -> List[str]:
    """The names of the terms that the text mentions and does not deny, in the order of the list."""
    matches = sorted((m.start(), m.end(), name) for name, pattern in terms.items() for m in pattern.finditer(text))
    found = set()
    last_denied_end = None
    for start, end, name in matches:
        if _is_denied(text, start, end, last_denied_end):
            last_denied_end = end
        else:
            found.add(name)
    return [name for name in terms if name in found]


def _terms(patterns: Dict[str, str]) -> Dict[str, "re.Pattern[str]"]:
    return {name: re.compile(rf"\b(?:{pattern})(?!\w)") for name, pattern in patterns.items()}


# --- Symptoms ------------------------------------------------------------------------------------------------------

_FEEL = r"(?:im|ive been|feel|feels|feeling|felt)(?: (?:so|very|really|just|all|completely|totally|quite|a bit|a little|constantly|always))*"
_CANT = r"(?:cant|couldnt|unable to|not able to|not been able to|havent been able to|hard to|difficult to|struggl(?:e|ing) to)"

SYMPTOMS = _terms({
    "low mood": rf"sad(?! (?:movie|film|song|story|music|ending|scene))|sadness|unhappy|miserable|depress(?:ed|ion)|{_FEEL} (?:down|low)",
    "hopeless": r"hopeless(?:ness)?|(?:lost|losing|no) (?:all )?hope",
    "worthless": rf"worthless(?:ness)?|{_FEEL} (?:useless|like a failure|like a burden)",
    "empty": rf"emptiness|empty inside|{_FEEL}(?: \w+,?){{0,3}}(?: and)? empty",
    "numb": r"numb(?:ness)?",
    "crying": r"(?:cry|crying|cried|cries)(?! (?:with laughter|laughing|from laughing|happy tears|of joy))|tearful|in tears",
    "lonely": rf"lonely|loneliness|{_FEEL} (?:alone|left out)|all alone",
    "isolated": r"isolated|isolation",
    "withdrawn": r"withdrawn(?! (?:from (?:the|a|my) |money|cash|rs|my |the |\d))|withdr(?:awn|awing|ew) from (?:everyone|people|friends|my friends|my family)",
    "anxiety": r"(?<!less )(?<!what is )(?<!whats )(?:anxious|anxiety)",
    "panic": r"panic|panics|panicked|panicking|panicky",
    "racing heart": r"racing heart(?:beat)?|palpitations?|heart(?:beat)? (?:(?:is|was|keeps|starts?|started|been|just|suddenly|still) )*"
                    r"(?:racing|pounding|thumping|beating (?:(?:so|very|too|really) )?(?:fast|hard|loud)|races|pounds)",
    "chest tight": r"tight(?:ness)? (?:in )?(?:my |the )?chest|chest (?:(?:is|was|feels|felt|feeling|gets|got|so|very|really|all) )*tight(?:ness|ening)?",
    "chest pain": r"chest pains?|chest (?:(?:is|was|really|still) )*(?:hurts|hurting|hurt|aching|aches|paining|pains)|pain in (?:my |the )?chest",
    "short of breath": rf"short(?:ness)? of breath|breathless(?:ness)?|{_CANT} breathe(?: properly)?|trouble breathing|difficulty breathing",
    "trembling": r"trembl(?:e|es|ed|ing)|shaking(?! (?:hands|my head))|shaky|shivering",
    "dizzy": rf"dizzy|dizziness|dizzier|giddy|giddiness|light ?headed(?:ness)?|{_FEEL} faint",
    "nausea": rf"nausea|nauseous|nauseated|queasy|{_FEEL} like (?:vomiting|throwing up)",
    "sweating": r"sweating|sweaty|cold sweats?",
    "headache": r"head ?aches?|migraines?",
    "trouble sleeping": (
        rf"insomnia|sleepless(?:ness)?|no sleep|lack of sleep|(?:awake|up) all night|"
        rf"(?:{_CANT}|havent|hardly|barely|didnt|dont) (?:(?:even|really|get|got|getting|fall|falling|any|to|enough|much|proper|properly|been) )*"
        rf"(?:sleep(?! (?:late|during|in class|early))|slept|sleeping|asleep)|"
        rf"not (?:(?:been|really|getting|any|enough|much) )*(?:sleeping|sleep)(?! (?:late|early))|"
        rf"(?:trouble|problems?|difficulty|difficulties|issues?)(?: (?:with|in|falling|getting|my))* (?:sleep|sleeping|asleep)|"
        rf"(?:poor|bad|disturbed|broken|less) sleep|sleep(?:ing)? (?:(?:is|has been|was|so|very|really) )*(?:bad|badly|poor|poorly|terrible|awful|messed up)|"
        rf"sleep (?:problems?|issues?|trouble)|keep waking up|wak(?:e|ing) up (?:every|all) night"
    ),
    "fatigue": r"fatigued?|no energy|(?:so|very|always|constantly|too|really|extremely) tired|tired all the time|drained",
    "exhausted": r"exhausted|exhaustion|burnt out|burned out|burnout",
    "restless": r"restless(?:ness)?|cant sit still|on edge",
    "anger": r"anger|angry|furious|rage",
    "irritable": r"irritable|irritability|irritated|snapping at",
    "brain fog": r"brain fog|foggy(?: (?:head|brain|mind))?|cant think (?:straight|clearly)",
    "poor concentration": (
        rf"(?:{_CANT}|dont) (?:(?:even|really|properly) )*(?:concentrate|focus)|(?:trouble|difficulty|problems?)(?: with| in)? (?:concentrat(?:ing|ion)|focus(?:ing)?)|"
        rf"(?:poor|no|lack of|losing|lost)(?: my)? (?:concentration|focus)"
    ),
    "memory problems": r"memory (?:loss|problems?|issues?)|(?:bad|poor) memory|forgetful|keep forgetting|losing my memory",
    "appetite change": r"(?:no|poor|low|less|lost(?: my)?|losing(?: my)?|loss of) appetite|appetite (?:is |has )?(?:gone|poor|low|bad|disappeared|changed)",
    "weight loss": r"weight loss|(?:lost|losing) (?:(?:so much|a lot of|too much|some) )?weight",
    "weight gain": r"weight gain|(?:gained|gaining|putting on|put on) (?:(?:so much|a lot of|too much|some) )?weight",
    "feeling unreal": rf"depersonali[sz](?:ation|ed)|dereali[sz]ation|{_FEEL} unreal|nothing (?:feels|seems) real|"
                      r"(?:detached|disconnected) from (?:myself|my body|reality)|outside (?:of )?my (?:own )?body",
})


# --- Warning signs -------------------------------------------------------------------------------------------------

_MEDICINE = r"(?:(?:all|my|the|taking|having) )*(?:(?!his |her |their )\w+ ){0,2}(?:medication|medications|medicines?|meds|antidepressants?|tablets|pills)"
# "I am not eating" is a warning sign; "I am not eating meat" is not. So the sentence has to end or turn here.
_AND_NO_FOOD_NAMED = (r"(?= ?(?:$|[.,!?;]|(?:much|properly|well|anything|enough|at all|for|since|or|and|but|because|these|lately|right|"
                      r"regularly|now|any ?more|today|food|either|all day|in (?:\w+ )?(?:days?|hours)|as|so|again|nothing)\b))")

RISK_BEHAVIORS = _terms({
    "stopped medication": (
        rf"(?<!dont want to )(?:stop|stopped|stopping|quit|quitting|skipping|skipped|not taking|not been taking|havent been taking|"
        rf"came off|went off|gave up|threw away) {_MEDICINE}|off (?:my|the) (?:medication|medicines?|meds|antidepressants?)"
    ),
    "not eating": (
        rf"stopped eating{_AND_NO_FOOD_NAMED}|not (?:(?:been|really) )*eating{_AND_NO_FOOD_NAMED}|"
        rf"havent (?:(?:been|really) )*(?:eaten|eating){_AND_NO_FOOD_NAMED}|(?:barely|hardly) (?:eat|eating|eaten|ate){_AND_NO_FOOD_NAMED}|"
        rf"(?:cant|couldnt|dont|didnt|not able to|havent been able to) (?:even )?eat{_AND_NO_FOOD_NAMED}|skipping (?:my )?meals|starving myself|dont feel like eating"
    ),
    "overeating": r"overeat|overeating|binge eating|eating too much|cant stop eating",
    "drinking alcohol": (
        r"(?:drink|drinks|drinking|drank) (?:(?:too much|a lot of|more|lots of|so much) )?(?:alcohol|whiskey|whisky|rum|vodka|beer)|"
        r"drink(?:ing)? (?:more|a lot|heavily|too much|every (?:day|night)|to (?:cope|forget|sleep))(?! (?:of )?(?:water|tea|coffee|milk|juice|fluids))|"
        r"(?:get|getting|got) drunk|using alcohol|alcohol (?:problem|addiction)"
    ),
    "using drugs": r"(?:take|taking|took|do|doing|using|use|tried|trying|on|addicted to|abusing) drugs|drug (?:use|abuse|addiction)|"
                   r"(?:smoke|smoking|smoked) (?:weed|ganja)|getting high",
    "self medicating": r"self medicat(?:e|es|ed|ing|ion)",
    "isolating": r"isolat(?:e|es|ed|ing) (?:myself|from everyone)|(?:avoid|avoiding) everyone|cut(?:ting)? (?:everyone|everybody|people|my friends) off|"
                 r"stopped (?:talking to|meeting|seeing|replying to) (?:everyone|people|anyone|(?:all )?my friends)|"
                 r"(?:havent left|not leaving|dont leave|never leave) (?:my |the )(?:room|house|home|bed)",
    "stopped sleeping": r"stopped sleeping|(?:havent|not) slept (?:at all |a wink )?(?:for|in|since)|"
                        r"(?:been )?(?:awake|up) for (?:two|three|four|five|six|[2-9]) (?:days|nights)",
    "sleeping too much": r"sleep(?:ing)? too much|oversleep(?:ing)?|sleep(?:ing)? all day",
    "left work or studies": r"quit (?:my )?(?:job|college|school|studies|course)|dropp(?:ed|ing) out",
})


# --- Behaviour patterns --------------------------------------------------------------------------------------------

_TECHNIQUE = (r"(?:breathing(?: (?:exercises?|techniques?))?|grounding(?: (?:exercises?|techniques?))?|meditat(?:ion|ing)|"
              r"(?:coping |calming |relaxation )?(?:techniques?|exercises?|skills)|coping tools?)")
_FEARED = r"(?:panic(?: attacks?| again)?|attack|anxiety(?: attacks?)?|losing control|fainting|passing out|the (?:feeling|symptoms))"
_AVOIDED = (r"(?:going|leaving|meeting|talking|seeing|facing|speaking|answering|driving|travelling|traveling|attending|eating out|being around|"
            r"people|everyone|everybody|friends|family|crowds?|crowded places|college|class|classes|school|work|calls|phone calls|places|parties|"
            r"public (?:places|transport)|social \w+|(?:the )?(?:metro|bus|buses|trains?|lifts?|elevators?|office|hostel))")

PATTERNS = _terms({
    "REASSURANCE_SEEKING": (
        r"am i (?:(?:really|going to be|even) )?(?:okay|ok|alright|normal|fine|safe|dying|(?:going|getting) (?:crazy|mad|insane)|losing my mind)|"
        r"(?:is|are) (?:this|it|these|my \w+|this feeling) (?:(?:really|just|even|all|a) )*(?:normal|serious|dangerous|anxiety|panic attack)|"
        r"will (?:i|it|everything|this) (?:(?:ever|really|all) )*(?:be (?:okay|ok|alright|fine|normal)|get better|feel better)|"
        r"can (?:anxiety|stress|panic) cause|(?:please )?tell me (?:im|i will be|ill be|its|it will be) (?:going to be )?(?:okay|ok|alright|fine|normal)|"
        r"(?:googl(?:ed|ing)|looked up|looking up|searched|searching)(?: (?:for|all|my|the|these|about))* (?:symptoms?|illness(?:es)?|diseases?)|"
        r"keep googling|"
        r"(?<!doctor )(?<!nurse )check(?:ed|ing)? (?:on )?my (?:symptoms|pulse|heart(?: ?(?:rate|beat))?|blood pressure|bp|temperature)|"
        r"(?:took|taking|measur(?:ed|ing)) my (?:pulse|blood pressure|bp)|"
        r"(?:went|gone|been) (?:back )?to (?:the |a |another )?(?:doctor|hospital|er|emergency) again|keep asking (?:people|everyone|my \w+|if|whether)"
    ),
    "SECOND_FLASH": (
        r"what if (?:i|ill|im) (?:(?:will|am|going to|get|have|having|start) )*(?:faint|fainting|pass out|die|dying|collapse|lose control|losing control|go crazy|"
        r"go mad|cant breathe|stop breathing|(?:a |an |another )?(?:panic|heart|anxiety) attack|panic(?:king)?)|"
        r"what if (?:it|the (?:panic|anxiety|attack|feeling)|this feeling) (?:(?:never|doesnt|wont|will) )*(?:comes? back|happens? again|starts? again|stops?|ends?|goes away|go away)|"
        r"what if something(?:s| is)? (?:(?:really|seriously|badly|very) )?wrong with (?:me|my \w+)|"
        rf"(?:scared|afraid|terrified|frightened|fear|worried|anxious|dread)(?: (?:of|about|that|to|ill|i|will|might|having|getting|have|get|another|a|the|next|more|my))* {_FEARED}|"
        r"(?:scared|afraid|terrified|worried) (?:that )?(?:it|the feeling) (?:will|might) (?:come back|happen again|start again|never stop)|"
        r"feel(?:s|ing)? like (?:im|i am) (?:going to )?(?:dying|die|faint|fainting|pass out|passing out|collapse|having a heart attack|losing control)"
    ),
    "AVOIDANCE": (
        rf"(?<!told me to )(?<!advised to )(?<!advised me to )(?<!said to )(?<!should i )avoid(?:ing|ed)? (?:(?:all|any|the|my|most|to|every) )*{_AVOIDED}|"
        r"(?:stopped|dont|cant|afraid to|scared to|too anxious to|too scared to)(?: go| going| step| stepping) (?:out(?:side)?|to (?:college|class|classes|school|work|parties))|"
        r"(?:cant|scared to|afraid to|dont|avoid) leav(?:e|ing) (?:my|the) (?:room|house|home|hostel)|"
        r"cancel(?:led|ling|ed|ing|s)? (?:all |my |our |the )*plans|make excuses (?:not to|so i dont)|"
        r"(?:sit|sitting|stay|staying|stand) (?:near|close to|next to|by) the (?:exit|door)"
    ),
    "OVERUSING_TECHNIQUES": (
        rf"(?:tried|used|did|done) (?:every|all|all the|every single|so many|every kind of|all kinds of)(?: \w+)? {_TECHNIQUE}|"
        rf"(?<!should i )(?<!to )keep (?:doing|trying|using|repeating)(?: (?:the|my|all|these|those|more|same))* {_TECHNIQUE}|"
        rf"(?:tried|try|trying|used|using|use|did|doing|do)(?: (?:the|my|some|a|this|deep|box|slow|lots of|a lot of))* {_TECHNIQUE}\b[^.!?;]{{0,50}} "
        r"(?:(?:didnt|doesnt|dont|isnt|not|wont)(?: (?:even|really|seem to))* (?:work|working|help|helping|enough)|nothing (?:works|helps)|no use|useless|over and over|again and again|all day|every (?:hour|few minutes|time)|"
        r"constantly|for hours|nonstop|\d+ times)|"
        rf"{_TECHNIQUE} (?:(?:just|really|never|also) )*(?:dont|doesnt|didnt|isnt|arent|not) (?:(?:even|really) )*(?:work|working|help|helping)"
    ),
})


# --- What the message is for ---------------------------------------------------------------------------------------

# The first match wins, so the clearest requests come first and "I feel ..." comes last.
_INTENTS = _terms({
    "QUESTIONNAIRE": (
        r"phq(?: ?9)?|gad ?7|gad (?:test|score|questionnaire)|questionnaires?|check my score|"
        r"(?:mental health|anxiety|depression|stress|wellness|self) (?:test|assessment|quiz|score|screening)"
    ),
    "HELP_SEEKING": (
        r"what (?:should|can|do|shall|must) i(?: \w+)? do|what (?:should|can) i|how (?:do|can|should|to)(?: i)? \w+|(?:please|pls|plz) help|help me|"
        r"(?:can|could|will) (?:you|someone|anyone) (?:please )?help|i need (?:some |your )?(?:help|advice)|need (?:some )?advice|any (?:advice|tips|suggestions)"
    ),
    "CHECK_IN": (
        r"feeling (?:(?:much|a bit|a little|so|really|very|lot|a lot|slightly|quite|pretty) )*(?:better|good|great|okay|ok|fine|happy|calm|calmer|relaxed)|"
        r"(?<!will )(?<!did )(?<!can )(?<!wish )i (?:feel|felt) (?:(?:much|a bit|a little|so|really|very|a lot|slightly|quite|pretty) )*(?:better|good|great|okay|ok|fine|happy|calm|calmer|relaxed)|"
        r"im (?:(?:doing|much|really|quite|pretty|all|very|so) )*(?:better|good|great|okay|ok|fine|well|happy|calm|relaxed)|doing (?:okay|ok|better|well|fine)|"
        r"(?<!have a )(?:good|great|nice) day|slept (?:well|better)|less (?:anxious|stressed|worried)|(?:things|mood|sleep|anxiety) (?:have |has |is |are )?(?:improved|improving|getting better)"
    ),
    "VENTING": (
        r"i feel|i felt|feeling|dont feel|not (?:feeling|okay|ok|good|fine|well)|feels like|im (?:so|just|tired|sick|done|fed up)|cant (?:cope|take|handle|deal)|couldnt cope|struggling|overwhelmed|"
        r"fed up|sick of|i hate|stressed|worried|scared|afraid|terrified|nervous|upset|frustrated|unfair"
    ),
})

# "I wish I was happy", "I can't calm down" and "trying to stay calm" are not signs of being well.
_ONLY_WISHED = re.compile(r"\b(?:wish|want|wanted|trying|tried|try|need|hope|used|pretend\w*|how|cant|couldnt|never|if|when|unable|help me)\b[^.!?;,]{0,30}$")


def intent_of(text: str, patterns: List[str], symptoms: List[str], risk_behaviors: List[str]) -> str:
    named = find(_INTENTS, text)
    if "QUESTIONNAIRE" in named:
        return "QUESTIONNAIRE"
    if "REASSURANCE_SEEKING" in patterns:
        return "REASSURANCE_SEEKING"
    if named:
        return named[0]
    return "VENTING" if symptoms or risk_behaviors or patterns else "GENERAL"


# --- Nervous system state (polyvagal) ------------------------------------------------------------------------------

_BODY_SIGNS = _terms({
    "DORSAL_VAGAL": (
        rf"feel nothing|dont feel anything|cant feel anything|{_FEEL} (?:disconnected|frozen|paraly[sz]ed|dead inside|nothing)|dissociat(?:ed|ing|ion)|"
        r"(?:im|i|ive|just|completely|have) (?:shut|shutting) down|(?:i|i just) froze|cant (?:even )?(?:move|get out of bed)|nothing matters"
    ),
    "SYMPATHETIC": (
        r"terrified|scared|frightened|afraid|nervous|worried|tense|stressed|overwhelmed|cant (?:calm down|relax|stop worrying)|racing thoughts|"
        r"thoughts (?:are |keep )?racing"
    ),
})
_WELL = re.compile(
    r"\b(?:(?:i feel|i felt|im|feeling)(?: (?:much|so|really|very|a bit|a little|quite|more|pretty|and|calm|happy|safe))* (?:better|connected|content|safe|good|great)|"
    r"calm(?! down)|calmer|peaceful|relaxed|grateful|happy(?! (?:birthday|new year|diwali|holi|eid|christmas))|laughed|(?<!have a )(?:good|great) day)\b"
)
_DORSAL_SYMPTOMS = {"numb", "empty", "feeling unreal"}
_SYMPATHETIC_SYMPTOMS = {"anxiety", "panic", "racing heart", "chest tight", "short of breath", "trembling", "sweating", "restless", "anger", "irritable"}


def polyvagal_hint(text: str, symptoms: List[str]) -> Optional[str]:
    """A cautious guess, or None when the text gives no real sign. Signs of distress always win over signs of calm."""
    signs = find(_BODY_SIGNS, text)
    if "DORSAL_VAGAL" in signs or _DORSAL_SYMPTOMS & set(symptoms):
        return "DORSAL_VAGAL"
    if "SYMPATHETIC" in signs or _SYMPATHETIC_SYMPTOMS & set(symptoms):
        return "SYMPATHETIC"
    for m in _WELL.finditer(text):
        if not _is_denied(text, m.start(), m.end(), None) and not _ONLY_WISHED.search(text[:m.start()]):
            return "VENTRAL_VAGAL"
    return None
