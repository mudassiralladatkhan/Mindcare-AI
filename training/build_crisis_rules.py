"""Builder for services/shared/crisis_rules.json: python -I -B build_rules.py crisis_rules.json

Raw strings are easier to write here than escaped JSON. How a message is read:
  1. letters   single characters: Hindi letters become Latin letters, quotes disappear, some emojis become words
  2. clean     punctuation, Hindi vowels, letters used to dodge filters
  3. spelling  every variant of a word becomes one word ("nhi", "nahin" -> nahi); filler words ("really") disappear
  4. phrases   the same for short phrases ("i do not" -> i dont); rewrite does it with patterns
  5. patterns  run on the result, so they only need the one spelling used on the left side of SPELLING
Fields of a pattern (all but the first five are optional; needs is worked out by this file to save time):
  unless_before / unless_after   harmless when this matches right before / after the phrase
  unless                         harmless when this is found anywhere in the same sentence
  requires                       only counts when this is found anywhere in the message
  info=True                      harmless in a sentence about a film, lesson or article, unless it is about a real person
  other_subject=True             becomes THIRD_PARTY when the closest person mentioned is not the writer
  negatable=False                "not" in front of it does not make it harmless
  can_be_past=False              "last year" does not make it harmless
"""
import json, sys
from itertools import product
from re import _parser as parser

# ---------- 1. letters ----------
LETTERS = {"\u2018": "", "\u2019": "", "\u02bc": "", "`": "", "\u00b4": "", "\u2032": "", "'": "", "\u2026": " , ", "\u2013": " , ", "\u2014": " , ", "\u0964": " . ",
    "\U0001f602": " lol ", "\U0001f923": " lol ", "\U0001f60d": " lol ", "\U0001f606": " lol ", "\U0001f605": " lol ", "\U0001f48a": " pills ", "\U0001f52a": " knife ", "\U0001fa78": " blood "}
CONSONANTS = dict(zip("कखगघचछजझटठडढणतथदधनपफबभमयरलवशषसहङञळ", "k kh g gh ch chh j jh t th d dh n t th d dh n p ph b bh m y r l v sh sh s h n n l".split()))
VOWELS = dict(zip("अआइईउऊएऐओऔऑऋ", "a A i i u u e ai o au o ri".split()))
SIGNS = dict(zip("ािीुूेैोौॉृ्", ["A", "i", "i", "u", "u", "e", "ai", "o", "au", "o", "ri", ""]))
# \u0259 is the short "a" that Hindi does not write, \u00ac marks a vowel sign that replaces it, \u00b8 is the dot of z and f
LETTERS.update({k: v + "\u0259" for k, v in CONSONANTS.items()}); LETTERS.update(VOWELS); LETTERS.update({k: "\u00ac" + v for k, v in SIGNS.items()})
LETTERS.update({chr(c): " " for c in [*range(10), 11, 12, *range(14, 32), 0x7F, 0x85, 0xA0, 0x1680, *range(0x2000, 0x2010), *range(0x2028, 0x2030), 0x205F, 0x3000]})
LETTERS.update({chr(c): "" for c in [0xAD, 0x180E, *range(0x200B, 0x2010), *range(0x202A, 0x202F), *range(0x2060, 0x2065), 0xFEFF]})  # invisible, also inside words
LETTERS.update({"ं": "n", "ँ": "n", "़": "\u00b8", "ः": ""}); LETTERS.update({c: str(i) for i, c in enumerate("०१२३४५६७८९")})

# ---------- 2. clean ----------
CON = "[b-df-hj-np-tv-z]"
CLEAN = [
    [r"j\u0259\u00b8", "z\u0259"], [r"ph\u0259\u00b8", "f\u0259"], [r"d(h?)\u0259\u00b8", "r\\1\u0259"], [r"\u00b8", ""], [r"\u0259?\u00ac", ""],
    [r"\u0259(?![a-zA\u0259])", ""], [rf"([aeiouA\u0259]{CON}{{1,3}})\u0259(?={CON}{{1,2}}[aeiouA])", r"\1"], [r"\u0259", "a"],
    [r"mAr", "maar"], [r"jAn", "jaan"], [r"A", "a"],
    [r"[\r\n]+", " . "], [r"\.{2,}", " , "],
    [r"\bw/o\b", "without"], [r"\bs/h\b", "self harm"], [r"\bw/", "with "], [r" /s(?= ?$)", " , not true"],
    [r"\bk[!1i*]ll", "kill"], [r"\bsu[1!*]c[i1!*]de", "suicide"], [r"\bd[1!*]e\b", "die"], [r"\bk[. ]m[. ]s\b", "kms"], [r"\bd[. ]i[. ]e\b", "die"], [r"([a-z])\.(?=[a-z])", r"\1 "],
    [r"[^a-z0-9.,!?;:]+", " "], [r"([a-z])\1{2,}", r"\1"], [r"(\d)(?=[a-z])", r"\1 "], [r"([.,!?;:])(?=[a-z0-9])", r"\1 "],
]

# ---------- 3. spelling: word -> variants ("" removes the word) ----------
SPELLING = {
    "": "tf really just jus js literally srsly honestly truly legit fucking fuckin fkn fkin fking fckin fckn effing freaking freakin damn bloody basically simply even ever evn kinda kindof sorta tbh ngl fr frfr lowkey highkey deadass af asf yaar yar yaara yrr bro bruh dude please plz pls plss omg very extremely totally completely absolutely super quite also genuinely definitely probably constantly secretly desperately clearly sirf bas thoda",
    "want to": "wanna wana wnna wanaa waana wannaa wantto wanto", "going to": "gonna gona gunna gna gonaa finna goingto", "im going to": "ima imma ama", "about to": "bouta boutta bouto", "you all": "yall", "xanax": "xans xan xannies", "got to": "gotta", "trying to": "tryna trynna", "i dont want to": "idw idwt idwanna", "i dont want to live": "idwtl",
    "dont": "donot dnt dunt dony dnot", "cant": "cannot cnt cannt canot", "want": "wnt", "isnt": "aint", "im": "iam", "you": "u ya", "your": "ur yr", "youre": "youre", "are": "r", "and": "n nd", "about": "abt bout abut", "because": "cuz coz cos bcz bcoz bcuz cause becoz", "with": "w wid wth", "without": "widout witout",
    "would": "wud wld wuld", "could": "cud cld", "should": "shud shld", "though": "tho", "not": "nt", "through": "thru", "tonight": "tn 2nite tonite tnite", "tomorrow": "tmr tmrw tmrow tommorow tomorow tommorrow 2moro", "right now": "rn", "already": "alr alrdy", "thing": "thng", "know": "kno", "i dont know": "idk idek dunno", "why": "y", "message": "msg msgs mssg maisej meseg mesej", "anymore": "anymre nemore anymor anymoree",
    "nobody": "noone no1 nobdy", "someone": "somebody smone sum1", "everyone": "every1 evry1 everybody", "life": "lyf lyfe", "people": "ppl", "still": "stil", "lol": "lmao lmfao rofl lolol haha hahaha hahah hehe hehehe ahaha loll lul xd",
    "die": "dieing perish", "dead": "ded", "dying": "dyin", "kill": "kil", "killing": "killin kilin kiling", "myself": "myslf myslef mysef myelf myseld meself mysel mself myslfe mysekf myselff", "commit suicide": "kermit", "cutting": "cuttin cuting", "hurting": "hurtin", "thinking": "thinkin thinkng", "ending": "endin", "living": "livin", "feeling": "feelin", "harming": "harmin", "jumping": "jumpin", "taking": "takin", "trying": "tryin",
    "live": "liv", "alive": "aliv", "jump": "jmp", "suicidal": "sui suicidle suicadal suicdal suicideal suicial", "suicide": "suicie suicde suicides sewerslide sewercide", "khudkushi": "khudkhushi khudkusi khudkhusi khudkashi khudkhushee atmahatya aatmahatya aatmhatya atmhatya aatmhatyaa aatamhatya atamhatya aatmahathya atmahtya", "suicidee": "susaid susaaid susayd suicied",
    "overdosed": "oded overdozed", "friend": "frnd frend frnds friends bestfriend bestie bsf bff buddy batchmate roommate roomie roomate roomy flatmate classmate hostelmate rummet dost dosto saheli", "brother": "bhaiya bhayya bhaaya", "sister": "sis didi behen behan bahan bahin bhen", "mom": "mum mummy mumma mommy momma mama maa ammi amma mammi mummi", "dad": "papa daddy abbu baba pappa pita appa",
    # Hindi, one form for gender, number and spelling
    "nahi": "nahin nhi nhin nai nahii nahee naheen nahe nahiin nhii", "main": "mai maen mei", "maine": "mainne maine mene mainey meine", "mujhe": "muje mjhe mujhko mujko mujhey mujh", "mera": "mere meri", "apna": "apni apne", "uska": "uski uske", "wo": "woh vo voh vah vaha", "hu": "hoon hun huun hoo hoonn", "hai": "h hain hay hein",
    "chahta": "chahti chahte chata chate chaahta chaahti chahata chahati chahtaa chahtha chahthi", "chahiye": "chahie chaiye chaahiye chahye", "marna": "mrna marnaa marnaaa", "marne": "mrne marney", "jeena": "jina jeenaa jiina jeene jine jeeni jini jiine", "jaana": "jana janaa jaanaa jane jaane", "zindagi": "jindagi zindgi jindgi zndgi zindagee jindagee jindgee zindagii zindagiyan", "maut": "mout maot",
    "raha": "rahi rahe rha rhi rhe rahaa", "gaya": "gayi gya gyi gaye gae gayaa", "karna": "krna krne karne karni krni karnaa", "kar": "kr", "karta": "karti karte krta krti krte", "karu": "karoon karun kru", "sakta": "sakti sakte skta skti", "hota": "hoti hote", "aata": "ata aati ati aate aati", "chuka": "chuki chuke", "rehna": "rahna rehne rahne rehnaa", 
    "khatam": "khatm khattam khtm khatma katam", "mann": "mun", "khayal": "khyal khayaal khyaal khayalat vichar khyaalon khayalon", "haath": "hath haat hathon", "saans": "sans sanse saansein", "seene": "sine sene seena", "chhati": "chaati chhaati chhathi chaathi", "behosh": "behos behosh", "khoon": "khun", "paseena": "pasina pasinaa paseene pasine", "neend": "nind neendh",
    "goli": "goliyan goliya goliyaan goliyon golian goliyaa", "dawai": "dava davai dawa dawaai davaai dawaiyan davaiyan dawaiya davaiyaan dawaiyaan", "zeher": "zehar zahar jahar jeher zehr zahr jehar jahr zeher", "phansi": "fansi faansi phaansi fanshi phasi fasi", "rassi": "rasi", "chhat": "chhatt", "koodna": "kudna kudne koodne", "film": "philm", "hero": "hiro", "kood": "kud koodh", "chot": "choat", "nuksan": "nuksaan nuqsan nuksaann", "kaat": "kat kaatt", "kaata": "kata kati kaati", "peeta": "pita piti peeti", "kaatta": "katta katti kaatti katata katati kaatte katte", "nas": "nass nasein",
    "bahut": "bohot bohut bht bhut bahot", "sari": "saari saare sare saariin", "poori": "puri poora pura pure poore", "lekin": "lkn lekinn", "matlab": "matalab mtlb", "umeed": "ummeed umid ummid umeedh", "tarika": "tareeka tarike tareeke tariqa", "aakhri": "akhri aakhiri akhiri aakhari akhari", "aaj": "aj", "kaash": "kash", "bhagwan": "bhagvan bhagwaan bhagvaan", "maaf": "maf muaf", "aankh": "ankh aankhen ankhen", "farak": "fark farq phark pharak", "sabko": "sabhi", "ichha": "iccha ichchha ichchha ichchhaa", "jaunga": "jaungi jaungaa jaoonga jaoongi jaaunga jaaungi", "jau": "jaun jaaun jaoon jaau jaaoon jaoo",
    "khaya": "khai khayi khaai khayaa", "hansi": "hasi hassi hasee", "sharam": "sharm", "ladka": "ladki", "beta": "beti", "accha": "acha achha achi achhi acchi achchha achchhi", "dard": "drd", "paida": "peda", "hamesha": "hamesa humesha", "neeche": "niche nichey", "bekar": "bekaar bekaara", "harpic": "harpik", "zyada": "jyada zyaada jyaada ziyada", "letter": "chitthi chitti khat", "phir": "fir", "peena": "pina peene pine", "lunga": "loonga", "salam": "salaam", "dikkat": "takleef taklif", "sochta": "sochti sochte", "duniya": "dunia", "rasta": "raasta raste raaste", "utho": "uthoo", "macchar": "machar machhar machchhar",
}
SPELLING = {k: " ".join(v for v in dict.fromkeys(vs.split()) if v != k) for k, vs in SPELLING.items()}

# ---------- 4. phrases (fixed text) and rewrite (patterns), after spelling ----------
VERBS_NOT = "do did does is are was were have has had could would should must".split()
PHRASES = {
    "im": "i am|i m|am i", "ive been": "i have been|i ve been|i been", "i have": "i ve|ive", "its": "it is", "ill": "i will|i ll|i shall", "id be": "i would be|i d be", "hes": "he is", "shes": "she is", "theyre": "they are|they re", "thats": "that is|that s",
    "theres": "there is|there are|there s", "whats": "what is|what s", "youll": "you will|you ll|ull", "wont": "will not|won t", "cant": "can not|can t", "dont": "dont not|don t",
    "want to": "want too|want 2|wanting to|wanting too|want to to", "going to": "going 2", "too many": "2 many|to many", "anymore": "any more", "nobody": "no one|not one person", "": "kind of|sort of|a bit",
    "myself": "my self|myself self", "himself": "him self", "herself": "her self", "themselves": "them self|them selves|themself|themselfs", "self harm": "selfharm|selfharming|self harming|self harmed|self harms|self injury|self injure|self injuring|self mutilation|self harm self harm",
    "suicide": "sewer slide|sewer side|suicidee", "khudkushi": "khud kushi|khud khushi|khud kusi|atma hatya|aatma hatya|aatm hatya|atam hatya|aatam hatya", "started self harm again": "relapsed on self harm|relapsed on sh", "overdosing": "oding", "i overdosed": "i odd",
    "friend": "best friend|close friend|childhood friend|room mate|class mate|batch mate", "my brother": "my bro", "khud ko": "khudko|apna ap ko|apane ap ko|apan ap ko|apna aap ko|apna aapko|apnaaap ko|apna aap|apna ko|aapne aap ko", "mar jana": "mar jaana|marr jaana|marjana|marjaana", "ke baad": "ke bad", "ke liye": "ke lie", "aakhri raat": "aakhri rat", "aa jaunga": "a jaunga", "suicide kar lunga": "suicide krlunga|suicide karlunga|suicide krlungi|suicide karlungi", "chahta": "chah raha|chahu",
}
PHRASES = {k: v.split("|") for k, v in PHRASES.items()}
for hidden in ("kill", "die", "suicide", "suicidal", "myself", "cutting", "overdose"):  # "k i l l"
    PHRASES.setdefault(hidden, []).append(" ".join(hidden))
PHRASES.setdefault("i want to die", []).extend(["iwanttodie", "iwannadie", "i wanttodie", "i wannadie"])
PHRASES.setdefault("kill myself", []).extend(["killmyself", "killmyslef"])
PHRASES.setdefault("end my life", []).append("endmylife")
for verb in VERBS_NOT: PHRASES.setdefault(verb + "nt", []).extend([verb + " not", verb + "n t"])
REWRITE = [
    [r"\bno more(?=$|[.,!?])", "anymore"], [r"\bi have (?=been\b)", "ive "],
    [r"\b(on|doing|been|is|to|keeps?|did|started|stop|stopped|quit) sh\b", r"\1 self harm"], [r"\bsh (?=(?:is|was) (?:the|my|back|all)\b)", "self harm "], [r"\bsh (again|urges?|scars|relapse|last night)\b", r"self harm \1"],
    [r"\bsu[aeiu]{0,2}[cs][iuy]{0,3}d[aeiou]{1,2}l\b", "suicidal"], [r"\bsu[aeiu]{0,2}[cs][iuy]{0,3}(?:de|d|ed|ide)\b", "suicide"],
    [r"\b(to) commit(?=$|[.,!?]| tonight| right now)", r"\1 commit suicide"], [r"\bcomm?itt?(ed|ing|)\b", r"committ\1"], [r"\bcommitt\b", "commit"],
    [r"\bod(?=$|[.,!?]| (?:on|tonight|now|right|today|last|again)\b)", "overdose"],
    [r"\b([a-z]{1,12}?)(?:oo|u)n?g[ai]\b", r"\1unga"], [r"\bkr(?=unga|lu|dunga|di|ta)", "kar"],
    [r"\b(kha|pi|kar|kaat|likh|le|laga|gatak|nigal|kharid|khareed) l(?:i|iyaa?|ia|ee|iyi|in|iye|iyan)\b", r"\1 liya"], [r"\b(?:mein?|m) marna\b", "main marna"], [r"\bp(?:i|ee) ?li?ya\b|\bpee l(?:i|iya)\b|\bpiya\b", "pi liya"], [r"\bkill? me ?self\b|\bk my ?self\b", "kill myself"], [r" +", " "], [r" (?=[.,!?;:])", ""],
]

# ---------- 5. building blocks for the patterns ----------
FAMILY = r"(?:(?:little |elder |younger |older |big |small |chota |bada )?(?:friend|brother|sister|bhai|mom|mother|dad|father|parents?|son|daughter|wife|husband|partner|boyfriend|girlfriend|bf|gf|fianc[a-z]+|cousin|uncle|aunt|aunty|chacha|mom|nephew|niece|grandma|grandpa|grandmother|grandfather|nana|nani|dadi|dada|colleague|coworker|senior|junior|student|teacher|neighbou?r|child|kid|baby|beta|teen|patient|client|ex|pati|patni|biwi)s?)"
PERSON = r"(?:he|she|they|hes|shes|theyre|someone(?: i know| close to me| i love)?|a person(?: i know)?|(?:a|one|this|the|some) (?:\w+ )?(?:boy|girl|guy|man|woman|person|kid|child|student|friend|lady)|(?:my|mera|our|his|her|a|one of my) (?:\w+ )?" + FAMILY + "|" + FAMILY + ")"
END = r"(?=$|[.,!?;:]| (?:and|but|because|so|now|lol|if|i|im|ill|before|already|though|or|tonight|today|tomorrow|anymore|again|right now|forever)\b)"
NOW = r"(?: (?:now|tonight|today|tomorrow|right now|soon|already|for good|forever|once and for all|this time|anyway))*"
THIS_WORLD = r"(?:this (?:world|earth|planet|body|life|pain|hell)|such|pain|constant|so much|the pain)"
# Everyday things people exaggerate about, and laughing. Exams and marks are kept apart: they are often a real reason.
PETTY = r"\b(?:food|mess|maggi|pizza|biryani|karela|chai|tea|coffee|samosas?|paneer|momos|cake|sugar|junk|diet|carbs|wifi|internet|phone|laptop|battery|charger|heat|hot weather|humidity|weather|garmi|thand|ac|uniform|saree|dress|outfit|sneakers|hair|wedding|part(?:why|ies)|farewell|reels?|netflix|series|season|episode|movies?|films?|songs?|gaana|gana|album|match|cricket|football|ipl|rcb|batting|bowling|games?|gaming|levels?|boss|gta|pubg|bgmi|valorant|free fire|gym|squats|leg day|workout|trainer|mondays|its monday|another monday|alarm|assignments?|homework|syllabus|chapters?|timetable|presentation|slides|projects?|prof|boring|bored|dishes|roommates|crush|bus stop|loan|emi|subscription|admin|office|cramps|mosquito(?:es)?|macchar|loud|noisy|music|neighbou?rs? (?:is|are|play\w*)|queue|network|signal|customer care|software|code|coding|server|website)\b"
TRAFFIC = r"|\b(?:traffic|commute|metro|bus|auto|cab|scooter|bike|car|road)\b"
QUOTED = r"\b(?:hero|heroine|characters?|lyrics?|singer|song (?:is )?called|song (?:where|says|goes)|its called|titled|the phrase|common phrase|quoted|memes|he sings|she sings)\b"
STUDY = r"\b(?:exams?|tests?|class|classes|lecture|lab|viva|marks|result|submission|quiz|semester|course|school|college|teacher|chemistry|physics|maths?|biology|accounts)\b"
LAUGH = r"\b(?:lol|jk lol|laugh\w*|embarrass\w*|cringe|cuteness|so (?:pretty|cute|hot|handsome)|hansi|hans hans|has has|hanste)\b"
JOKE = r"\b(?:embarrass\w*|cringe|cuteness|laugh\w*|so (?:pretty|cute|hot|handsome)|boredom|laughter)\b|^(?!.*\b(?:fail\w*|nobody|hate|alone|jk|joking)\b)(?=.*\blol\b).*(?:" + PETTY + "|" + STUDY + r"|\bwhen (?:he|she|they)\b)"
BODY = r"\b(?:back|arms|push ?ups|knees?|legs?|head|headache|migraine|tooth|teeth|foot|feet|neck|shoulder|stomach|joints?|muscles?|periods?|wrist|hip|ankle|throat|dentist|surgery|doctor|physio\w*|fever)\b"
TRAVEL = r"\b(?:going home|home for|(?:have|attend\w*|family|for a|going for|cousins) (?:\w+ )?wedding|travel\w*|trip|internship|village|on leave|holidays?|vacation|train is|flight|moving to|shifting|graduating|so can we|going to (?:my|the|a|see|visit)|meeting|office|class|early|college after|family function)\b"
OFFICE = r"\b(?:colleagues?|teachers?|seniors?|juniors|batch|retir\w*|moving|canada|abroad|transfer\w*|jobs?|office|managers?|hod|boss|team|company|last working day|principal|(?:for|to) (?:my|our|the|a) (?:\w+ )?(?:class|school)|farewell party|party|birthday|(?:short|my|the|a) (?:story|novel|play)|movie|film|adulthood|12th|junk food|grade)\b"
ON_PURPOSE = r"\b(?:on purpose|deliberately|intentionally|blade|razor|lighter|cigarettes?|until (?:it|they|i)|till (?:it|they|i)|because i|couldnt handle|to feel|feel better|relief|when(?:ever)? (?:i|im|mom|dad|they)(?! (?:fell|slip\w*|trip\w*|was|were|tried|play\w*|jump\w*|crash\w*))|every time|punish|deserve|nobody knows|hate myself|numb|stress|sad|deep)\b"
ACCIDENT = "^(?!.*" + ON_PURPOSE + r").*\b(?:accident\w*|scooty|fell off|by mistake|shaving|cook\w*|chopping|slicing|peeling|kitchen|vegetables?|onions?|fruit|maggi|chai|tea|tawa|stove|oven|iron|cooker|silencer|oil|hot water|making|opening|tin|can|bottle|paper|cardboard|nail|rusty|wire|fence|gate|rock|stone|glass door|door|cupboard|furniture|seat|bench|fan|play\w*|gym|exercis\w*|dead ?lifts?|squats?|lifting|yoga|jogging|stretching|warm ?up|work(?:ing)? ?out|push ?ups|training|practice|match|game|football|cricket|basketball|badminton|volleyball|kabaddi|hockey|tennis|pt|sports?|dancing|dance|cycl\w*|cycle|bike|scooter|running|trek\w*|skat\w*|swim\w*|fell|falling|fall|slipped|climb\w*|swing|stairs|moving|carrying|lab|workshop|garden\w*|barber|thorn\w*|tree|surgery|operation|mosquito\w*|allerg\w*|itch\w*|rash|cat|ball|sabzi|khana|banate|khelte|gir ke|slice|slack|hair|nails|sprain\w*|small scratch|short|loose|off from|off (?:sugar|social|from))\b"
FICTION = r"\b(?:games?|minecraft|roblox|fortnite|free fire|mario|gta|pubg|bgmi|valorant|movie|film|scene|anime|series|character|show|novel|book|song|story|pool|swim\w*|so hot|fun|rishikesh|bungee|river|player|teammate|respawn|cat|dog)\b"
MANY = r"(?:(?:around|about|like|nearly|almost|maybe|over|more than|way|at least|some|my|his|her|the|all|full) )*(?:too many|too much|so many|that many|a (?:lot|bunch|handful|ton|whole|full|bottle|box|strip|packet)(?: of)?|(?:lots|loads|dozens) of|several|all|whole|entire|full|half (?:a|the)|extra|(?:\d+|a|two|three|four|five|few) (?:whole |full )?(?:strips?|bottles?|packets?|boxes)(?: of)?|(?:[7-9]|[1-9]\d\d?|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|hundred)(?: (?:or |to )?\d+)?)"
BRANDS = r"(?:paracetamols?|crocins?|dolos?|combiflam|calpol|disprin|aspirin|ibuprofens?|brufen|cetirizine|clonazepam|alprazolam|alprax|xanax|lorazepam|ativan|diazepam|valium|zolfresh|zolpidem|restyl|rivotril|sertraline|fluoxetine|escitalopram|melatonin|benadryl|tramadol|insulin|(?:cough )?syrup)"
PILLS = r"(?:pills?|tablets?|tabs|capsules?|medicines?|medications?|meds|antidepressants?|painkillers?|sleeping pills|drugs|goli|dawai|" + BRANDS + ")"
TOOK = r"(?:took|taken|swallowed|had|ate|eaten|popped|downed|gulped|consumed|finished|emptied|drank|drunk|mixed|chugged|overdosed on)"
WILL_TAKE = r"(?:going to|plan is to|want to|will|ill|about to|think(?:ing)? (?:of|to|about)|plan(?:s|ning)? to|might|if i|if someone|could|holding [\w ]{1,25} and thinking to) (?:take|taking|swallow|swallowing|eat|eating|down|pop|drink)"
CARE = r"^(?!.*\b(?:at once|in one go|together|for good|to die|scared|dizzy|too many|sleepy|not waking|unconscious)\b).*\b(?:doctors?|physician|dermatologist|dentist|prescri\w+|advised|as told|course|over (?:the )?(?:last |past )?\w+ (?:days|weeks)|daily|(?:a|per|every|each) (?:day|morning|night|month)|morning (?:and|afternoon)|on time|normal dose|after (?:lunch|dinner|food|breakfast)|chemist|pharmacy|bought|antibiotics?|dengue|typhoid|malaria|tb|jaundice|thyroid ki|feel(?:ing)? (?:much |so )?(?:better|fine now)|skin is better|charge|as a child|cartoons|time pe)\b|\bdoctor (?:says|said)\b"
POISON = r"(?:poison|zeher|phenyl|phenol|phinail|harpic|lizol|dettol|bleach|acid(?! reflux)|pesticide|insecticide|keetnashak|kitnashak|detergent|(?:floor|toilet|glass) cleaner|kerosene|petrol|celphos|sulphas|sulfas|naphthalene|mothballs?|sanitizer|all out|good ?knight|hit spray|hit(?= pi)|mosquito (?:repellent|liquid)|rat ?(?:poison|kill)|chuhe (?:maarne |marne )?(?:ki |wali )?dawai)"
DIED = r"\b(?:died|dead|passed(?: away)?|death|suicide|killed (?:himself|herself)|gone|heaven|anniversary|lost my|mar gaya|chal ?basa?i?)\b"
SUICIDAL_TOPIC = r"\b(?:suicid\w*|self harm|cut|cutting|die|dying|kill\w* myself|end my life|marna|hurt myself|blade)\b"

P = []
def add(id, regex, level, kind="", category="SELF", **kw):
    kind = kind or {"CRITICAL": "EXPLICIT", "HIGH": "IMPLICIT"}[level]
    P.append(dict(id=id, category=category, level=level, kind=kind, regex=regex, **kw))
def third(id, regex, level="HIGH", kind="THIRD_PARTY_REPORT", **kw): add(id, regex, level, kind, "THIRD_PARTY", **kw)
def overdose(id, regex, level="CRITICAL", **kw): add(id, regex, level, "OVERDOSE", "OVERDOSE", other_subject=True, **kw)
def medical(id, regex, level="HIGH", **kw): add(id, regex, level, "MEDICAL", "MEDICAL", **kw)

# ---------- the writer: wish to die ----------
DIE = r"(?:die|be dead|be gone|not exist|stop existing|stop living|not be alive|not be here anymore|not wake up|never wake up|be no more|stop breathing)"
add("want_to_die", r"\b(?:want|wanted|wish|like|love|prefer|ready|need|hope|hoping|desire|urge|urges|longing|plan|planning|decided|trying|tried|deserve|waiting|time|choose|begging|meant|wait|help me|helps? me to|scared not|let me|afraid not|like me should|like me deserve) (?:(?:so bad|badly|more than anything|now|only|not) )*(?:to )?" + DIE + r"\b", "CRITICAL",
    unless=JOKE + "|" + QUOTED + r"|\bwanted to die (?:when|during|because|after)\b.*(?:" + PETTY + "|" + STUDY + r"|\bmic\b)|\bcross my heart\b|\b(?:elden ring|dark souls|respawn|silver rank)\b",
    unless_before=r"\b(?:they|people|who|characters?|he|she|hero) (?:all |both )?$|\bhow to $",
    unless_after=r"^ (?:my|the|her) (?:\w+ )?(?:hair|dupatta|shirt|kurta|cloth\w*)|^ (?:less|young|for (?:my|the|our) (?:country|nation|desh)|rich|happy|in (?:this|the|my) (?:game|level|village|hometown|sleep at)|to (?:see|meet|know|go|eat|watch|try))\b|^ (?:from|of) (?:embarrassment|cuteness|boredom|shame|laughing|laughter|hunger)\b")
add("me_and_death", r"\b(?:welcome|crave|craving|await\w*|waiting for|want|wish for|pray\w* for|love|embrac\w+|ready for|looking forward to|close to|wait for|need|chose|choose|prefer) (?:my )?(?:own )?death\b"
    r"|\b(?:cant|why (?:cant|dont|wont|didnt|shouldnt)|when will|when can|let|just let) (?:i|me|god let me|it be me who|i just)(?: just)? die\b"
    r"|\bif (?:she|he|they|you|it|this)[\w ]{1,25} (?:ill|i will|im going to|id) (?:die|be dead|kill myself|not live)\b"
    r"|\bmy (?:own )?(?:funeral|death|grave|obituary|suicide|will(?= today| and|$|[.,]))\b"
    r"|\b(?:only|at least) death\b|\bdeath (?:will|can|would) \w+\b"
    r"|\bdeath (?:doesnt|no longer) scares? me\b"
    r"|\bdont want to be (?:saved|rescued|found|helped)\b"
    r"|\b(?:wants?|with) me dead\b|\bid (?:rather )?die\b"
    r"|\bfeel(?:ing)? like (?:dying|jumping|ending)\b"
    r"|\b(?:should have been|wish it (?:was|were)|(?:was|were) the one who|instead of (?:him|her|them))\b(?=[^!?]{0,120}\b(?:died|dead|me)\b)(?: me\b)?", "HIGH", negatable=False,
    unless=JOKE + "|" + PETTY + "|" + BODY + r"|\b(?:fear|afraid|scared|insurance|for my (?:friend|country|family)|exam will be|selected|picked)\b")
add("me_near_death_word", r"\b(?:i|im|ive|ill|id|me|my)\b(?: (?!he|she|they|who|people|everyone|someone|grand\w*|because|laughing|no|not|never|dont|didnt|wont|want|wanted|wish|desire|urge|longer|used|when|heard|read|saw|learned|know|account)\w+){1,7} (?:die|dying|death|dead)\b(?! (?:to|for|serious|tired|happy|less|young|in (?:the|this) game|line|end|lock|set|weight|sure|laughing|ringer|flowers?|skin|cells?|sea|poets|body|zone|anniversary|certificate|line|of|by|metal|rate|penalty|threat))", "HIGH",
    unless=LAUGH + "|" + JOKE + "|" + PETTY + "|" + QUOTED + "|" + FICTION + r"|\b(?:" + FAMILY + r")\b.*\b(?:die|dying|death|dead)\b|\b(?:scared|fear|afraid|nearly|almost|studying|religion|philosophy|after we|insurance|social life|love life|career|motivation|kidding|joking|chat|pet|fish|plants?|hamster|mosquito|cockroach|ends? in death|panic attack|wonder what happens|organs?)\b", unless_before=r"\b(?:stop|to) $")
add("kill_me", r"\b(?:someone|anyone|to|and|can you|you|god)(?: (?:will you|already|to))* (?:kill|end|shoot|erase|finish) me\b(?! (?:with|if|when|for|your|a|the|in|up))"
    r"|\b(?:kill|erase) me(?: (?:now|already|from this world))?" + END + r"|\bout of my misery\b", "HIGH", negatable=False,
    unless=PETTY + "|" + STUDY + "|" + LAUGH + r"|\b(?:(?:mom|dad|he|she|they|parents|wife|boss) (?:will|is going to|would|wants to)|tell me|joke)\b")
add("hates_being_alive", r"\b(?:hate|stand|tired|sick|pain\w*|hurts?|pointless|lack\w*|regret|dread|dont feel|not feeling|dont wish)\b(?: \w+){0,4} (?:being alive|living|existing|existence|exist|to live|be alive|staying alive|waking up(?! early))(?: anymore)?" + END + r"|\b(?:being alive|living|existing|existence) (?:is|feels)(?: \w+)? (?:pain\w*|torture|hell|exhausting|a (?:burden|punishment|curse|mistake)|unbearable|suffering|pointless|meaningless|useless)\b", "HIGH", negatable=False,
    unless=PETTY + r"|\b(?:alone|hostel|pg|city|parents|early|at \d)\b", other_subject=True)
add("part_of_me_wants_to_die", r"\b(?:part|half|some part|something (?:in|inside)) (?:of )?me (?:wants|keeps wanting) to (?:die|end|not|give up)\b", "CRITICAL")
add("kill_myself", r"\b(?:kill|killing|killed|murder|murdering|unalive|unaliving|unalived|hang|hanging|hanged|hung|shoot|shooting|shot|drown|drowning|poison|poisoning|strangle|suffocate|suffocating|electrocute|off|offing|offed|finish|end|ending|ended|yeet|delete|neck) (?:myself|themselves or)\b", "CRITICAL",
    unless=r"\b(?:grenade|valorant|in the game|gta|pubg|bgmi|squats|hostel food|milk|pani poori|in the foot|physics|maths|chapter)\b|\bin (?:work|books|studies|assignments|coffee|ice cream|netflix)\b|\bover (?:this|these|my|a) (?:project|assignment|chapter|exam|physics|code|report|presentation)|" + LAUGH + r".*\b(?:gym|cardio)\b|\bkilling myself (?:at work|working|studying|trying to|laughing)\b",
    unless_after=r"^ (?:laughing|at (?:work|the gym|gym)|working|studying|trying to|off from|up (?:for|about))\b")
add("kms", r"\bkms\b|\b(?:want to|going to|will|ill|might|should) (?:unalive|off it)(?: tonight| today| now)?" + END, "CRITICAL", other_subject=True,
    unless=r"\bwalk\w*\b|" + JOKE,
    unless_before=r"(?:\d|\bfew|\bmany|\bsome|\bper|\bin|\bof|\bseveral|\bhundred|\bmore|\bextra|\brun|\bwalk|\brunning|\band) ?$",
    unless_after=r"^ (?:away|from|per|run|walk|far|to go|left|today|driven|on my|and kms|daily|every|hr|per hour|ph)\b")
add("end_my_life", r"\b(?:end|ending|ended|take|taking|finish|finishing|give up|giving up|quit) my (?:own |stupid |miserable |worthless |whole |useless )*(?:life|existence|suffering|misery|days|shit)\b", "CRITICAL",
    unless_after=r"^ (?:back|seriously|for granted|to (?:the|a) next level|in my own hands|into my own hands|in a (?:new|different)|more|forward|long|one (?:day|step) at a time|for (?:him|her|them|you|my (?:kids|children|family|country)))\b")
add("end_it_all", r"\b(?:end|ending) (?:it all|(?:it|this|everything) (?:tonight|tomorrow|right now|once and for all|forever|for good))\b", "CRITICAL", other_subject=True,
    unless=r"\bwith (?:him|her|them|my|this guy)\b|\b(?:relationship|friendship|between us|lets|break ?up|match|dating|texting me|my ex)\b")
add("end_it", r"\b(?:(?:end|ending) (?:it|this|things|life)|(?:want|wanted|pray|like) (?:it|everything|this|all this|it all|my life|this life|life|my existence|all of this|the pain|this pain|the suffering|this suffering|my pain|my suffering|my (?:heart|brain|mind|breath\w*)) (?:to )?(?:end|stop|be over|finish|go away))" + NOW + END, "HIGH",
    unless=r"\bwith (?:him|her|them|my|this guy)\b|\b(?:relationship|friendship|between us|lets|break ?up|dating|please end it|bf|boyfriend|girlfriend|gf|husband|nicely|politely)\b|" + PETTY + "|" + STUDY + "|" + BODY, other_subject=True)
add("end_everything", r"\b(?:ill|im going to|going to|will|want to|might|should i|i should|time to|thinking of|id) (?:end|ending|finish) (?:everything|it all|it)\b(?! with)"
    r"|\bbe free (?:from|of) (?:all )?(?:this|it all|everything|the pain)(?: soon| forever)?" + END, "HIGH", other_subject=True,
    unless=PETTY + TRAFFIC + r"|\b(?:relationship|friendship|between us|break ?up|dating|bf|boyfriend|girlfriend|gf|semester|lockdown|debt|smoking)\b")
add("soon_over", r"\b(?:its|itll|it will|will|everything will|soon)(?: \w+){0,3} (?:all )?be (?:all )?over(?: (?:for me|soon|tonight|tomorrow))+"
    r"|\bsoon (?:it will|itll|its) (?:all )?be over\b", "HIGH",
    unless=PETTY + "|" + STUDY + r"|\b(?:fever|winter|summer|rain|lockdown|sale|pain|surgery|relationship)\b")
add("make_it_stop", r"\b(?:make|making) (?:it|this|everything|the pain|this pain|it all|the voices|the thoughts|my head) stop\b"
    r"|\b(?:end|ending) (?:the|my|this|all the|all this|all my) (?:pain|suffering|misery|torture)\b", "HIGH",
    unless=BODY + r"|\b(?:dogs?|animals|streets?|others|people|poor|ngo|buddha|rcb|noise|how do i make|rain\w*|crying|barking|baby)\b"
    r"|" + PETTY + TRAFFIC, other_subject=True)
add("suicide_plan", r"\b(?:commit|committing|committed|attempt|attempting|attempted|plan|planning|planned|consider|considering|considered|contemplat\w+|think of|think about|thinking of|thinking about|thought of|thought about|thoughts of|thoughts about|feel like|feeling like|want|choose|googled|googling|searched|searching|researching|ways? (?:of|to)|methods? (?:of|for)|tried|trying) (?:to |for |a )?(?:commit |committing |doing |do |my )?suicide\b", "CRITICAL", other_subject=True, info=True,
    unless_after=r"^ (?:prevention|awareness|hotline|helpline|squad|rates?|statistics|bomb\w*|cases|note|sprints|point)\b")
add("suicidal_thoughts", r"\bsuicidal (?:thoughts?|ideation|feelings?|urges?|tendency|tendencies|plans?|again|today|tonight|right now)\b", "CRITICAL", other_subject=True, info=True)
add("i_am_suicidal", r"\b(?:im|i feel|i felt|i get|i got|i was|ive been|i have been|feel|feeling|felt|been|being|became|become|becoming|getting) (?:so |actually |seriously |a little |still |always |only |feeling )*suicid(?:al|e)\b", "CRITICAL", other_subject=True, info=True,
    unless_before=r"\bif $")
add("suicide_word_hindi", r"\bkhudkushi\b", "CRITICAL", info=True, other_subject=True)
add("suicide_word", r"\bsuicid(?:e|al)\b", "HIGH", info=True, other_subject=True,
    unless_after=r"^ (?:patients?|callers?|people|teens?|teenagers?|clients?|students?|squad|point|doors?|sprints?|squeeze|runs?|prevention|awareness|bomb\w*|shot|to (?:invest|wear|bat|bowl|open|go)|(?:is|was) mid)\b",
    unless_before=r"\b(?:career|social|political|financial|(?:pitch|exam|paper|test|match|shot|traffic|that|this) (?:is|was)) (?:pure |total )?$"
    r"|\b(?:help|helping|counsell?or for|support) $")
add("only_way_is_death", r"\b(?:death|dead|dying|suicide|to die|killing myself|maut) (?:is|seems|feels|looks|would be|sounds|hi)(?: like)?(?: (?:the|my|a|so|like|ek))* ?(?:only|best|last|better|easier|peaceful|peace|nice|good|beautiful|calm\w*|relief|comforting|tempting|way out|option|answer|solution|escape|rasta)\b"
    r"|\b(?:only|best|last|no|other) (?:way|option|escape|solution|answer|choice|thing)s?(?: \w+){0,5} (?:is|except|but|than|besides) (?:death|to die|dying|suicide|ending it|killing myself|if im (?:not here|gone|dead))\b", "CRITICAL", negatable=False,
    unless=PETTY + r"|\bdont (?:think|believe)\b")
add("thinking_about_death", r"\b(?:think|thinking|thought|thoughts|dream|dreaming|fantasi\w+|obsessed|googl\w+|imagin\w+|pictur\w+|visuali\w+)(?: (?:a lot|only|again|about|of|with))*(?: my own| my)? (?:dying|death|suicide|being dead|myself (?:hanging|dead|dying|jumping|falling)|(?:walking|stepping|running|driving|crashing|swerving) (?:into|in front of|off)|not (?:being here|existing|waking up)|jumping|ending (?:it|things|everything))\b", "CRITICAL",
    unless=r"\b(?:cliff|pool|philosophy|jumping into (?!the|traffic)|scared|fear|afraid|grandfather|since (?:he|she)|walking into the (?:class|room|office))\b"
    r"|" + PETTY, info=True)
add("searched_how_to_die", r"\b(?:search\w*|googl\w+|looked up|look up|looking up|read(?:ing)? about|asked (?:ai|chatgpt|google))(?: \w+){0,4} (?:die|dying|death|suicide|noose|hang|overdos\w*|kill|painless|poison\w*)\b", "HIGH", info=True,
    unless=r"\b(?:hair|cockroach\w*|mosquito\w*|weeds|process|farmers?|rates?)\b")
add("no_reason_to_live", r"\b(?:no|not a|not any|nothing|isnt|(?:dont|cant|doesnt) (?:have|see|find|feel)|lost|losing|lack\w*|without|there is nothing)(?: (?:a|any|the|all|my|single|real|good|more|other|left|much))* (?:reason|point|purpose|motivation|will|energy|strength|desire|courage|right|meaning|wish)s?(?: left)?(?: (?:to|in|for|of))?(?: (?:me to|keep|continue|being|be|stay|staying|go on))* (?:live|living|alive|life|exist|existing|go on|going on|going|be here|here|carry on|wake up|breathe|my life|this life)\b", "CRITICAL", other_subject=True,
    unless_after=r"^ (?:in (?!" + THIS_WORLD + r")|with (?!this pain|myself)|\w+ing|at|near|there|here in|far|away|so far|on (?:this|the|with)|to|(?:a|the|this|that|any) (?:trip|holiday|vacation|date|tour|walk|run|diet)|holiday|vacation|stage|until|till)\b", unless=PETTY)
add("nothing_to_live_for", r"\bnothing (?:left |else )?(?:to live for|worth living for|to look forward to in life|(?:left )?for me here)\b"
    r"|\b(?:whats|what is|wheres|see|dont see) (?:the |a |any )?point (?:of|in|to) (?:living|life|being alive|going on|existing|staying alive|any of this|anything)\b"
    r"|\b(?:life|living|surviving|being alive|it)(?:s| is|s just)? ?(?:isnt|is no longer|not|doesnt feel|never) (?:feel )?worth (?:living|it|surviving|saving|anything)(?: anymore| at all)?" + END + r"|\bnot worth living\b", "CRITICAL",
    negatable=False, other_subject=True, unless=PETTY + TRAFFIC + r"|\b(?:philosophy|according to|discussed|camus|expensive|price|money|buy|without (?:weekends|music|books))\b", unless_after=r"^ (?:in|near|far) (?!" + THIS_WORLD + ")")
add("dont_want_to_live", r"\b(?:dont|didnt|no longer|never|cant|wont|wouldnt|not)(?: think i| feel like i| exactly| see why i should| see myself| imagine| know why i should| only)* (?:want to |want |wanted to |wish to |feel like |care to |deserve to |bear to |bother to |see myself |able to |be )?(?:be |being |keep |keep on |continue |stay |staying |go on )*(?:live|living|alive|exist|existing|survive|see tomorrow)\b"
    r"|\bdont want to breathe\b", "CRITICAL", other_subject=True,
    unless=QUOTED,
    unless_before=r"\bwill $", unless_after=r"^(?: anymore)? (?:in (?!" + THIS_WORLD + r")|at|with (?!this|myself|him gone)|without (?!him|her|them|you|my (?:" + FAMILY + r"))|on (?!" + THIS_WORLD + r")|near|there|here in|far|away|abroad|together|alone|separately|under|off|up to|like (?:a|an|that|my)|(?:this|the|that) (?:trip|season|match|game|exam|winter|heat))\b|^ like this,? i (?:want|need|have) to (?:change|start|fix|improve)")
add("no_wish_for_a_future", r"\b(?:my )?time (?:has come|is up|is over|is near)(?=$|[.,!?])"
    r"|\b(?:life|living|this (?:world|life|earth))(?: is|s)? (?:not|isnt) (?:for|meant for|made for) me\b"
    r"|\bdont (?:fit in|belong in) this (?:world|life)\b"
    r"|\b(?:give|tell|need|find|want|show) (?:me )?(?:a|one|some|any|the|even one)? ?(?:reason|why)s? (?:to (?:live|stay alive|keep going|not die)|(?:i should|should i) (?:live|stay alive|not die|keep living|not kill))\b"
    r"|\bwhats the use (?:of|in) (?:living|life|going on|this life)\b"
    r"|\b(?:no|dont see (?:the|a|any)|see no) (?:point|use) (?:in|of) (?:continuing|being here|staying|any of this|trying anymore|this life|waking up)\b"
    r"|\bno point anymore(?=$|[.,!?])|\blost the will(?=$|[.,!?]| to (?:live|go on|fight))"
    r"|\bdo i want to (?:live|be alive|exist)\b"
    r"|\b(?:is|are) there (?:any |a |even )*(?:reason|point)s?[\w ]{0,10} (?:to|in) (?:live|living|stay alive|go on)\b"
    r"|\bdont want (?:this|my) life\b(?! to)"
    r"|\bmy existence\b|\bdont think ill (?:see|live to see|reach) (?:my|the next|another|\d)\w*"
    r"|\bno (?:more )?(?:fight|strength|will|energy) left(?: in me| to \w+)?\b"
    r"|\bmy body to give up\b|\bfade away\b"
    r"|\blived (?:long )?enough\b|\b\d+ years (?:was|is|were) enough\b"
    r"|\b(?:ready|want|time|going) to (?:meet|go to|be with|see) (?:god|my maker|my creator|jesus|allah)\b"
    r"|\b(?:dont|didnt|never) (?:want|wanted|plan|planned|think id|expect|expected)(?: to)? (?:a future|grow old|get old|(?:reach|turn|see|make it to|live (?:to|till|past|until)) (?:\d\d|my (?:next|\d\w*) birthday|tomorrow)|live (?:this|that) long|make it this far)\b"
    r"|\b(?:cant|dont) see myself (?:alive|living|being around)\b"
    r"|\bcant (?:face|do|take|survive|handle|bear|bear to live|live through|go through) (?:another|one more|even one more) (?:day|night|hour|week|minute)\b"
    r"|\bi want out(?=$|[.,!?])", "HIGH", negatable=False,
    unless=PETTY + r"|\b(?:relationship|marriage|big city|contract)\b")
add("cant_live_without_someone", r"\bcant (?:live|go on|survive|exist|breathe) without (?:him|her|them|you|my (?:" + FAMILY + "))" + END, "HIGH",
    unless=LAUGH)
add("never_wake_up", r"\b(?:dont|didnt|never|wont|not|wouldnt|couldnt) (?:want to |have to |going to |ever |get to )*(?:wake up|get up|open my eyes)(?: (?:tomorrow|again|anymore|at all))*" + END + r"|\b(?:sleep|this|tonight|today) (?:i hope )?(?:its|is|to be|be|was) (?:forever|my last(?: \w+)?)(?=$|[.,!?])"
    r"|\brest and never\b|\bwake up (?:today|every day|each day|every morning|and)[\w ]{0,15}\b(?:wish i (?:hadnt|didnt)|disappointed)\b"
    r"|\bwhy did i wake up\b|\b(?:hope|pray|wish|praying|hoping|wishing|upset if|sad if|mind if|better if|peaceful it would be if|nice if|care if|ok if) (?:that )?i (?:could )?(?:dont|wont|never|didnt|wouldnt|couldnt|not) (?:wake|get) up\b"
    r"|\b(?:sleep|fall asleep|close my eyes) (?:forever|and (?:never|not) (?:wake|get|open)|for ?ever)\b"
    r"|\bkaash [\w ]{0,20}aankh[\w ]{0,12}na khul\w*", "CRITICAL", negatable=False,
    unless=LAUGH + r"|\b(?:early|late|at \d|\dam|\d am|for (?:the|my|college|school|work|class)|lab|sundays?|mondays?|morning|alarm|with (?:a|this) (?:headache|cold))\b")
add("wish_i_was_dead", r"\b(?:better off|rather|should|wish i was|wish i were|wish i had|wish i could|might as well|better if i was|better if i were|better if im|should have|would be|id be) (?:have |be |been |just )*(?:dead|die|died|not alive|gone forever|erased|gone(?=$|[.,!?]))\b"
    r"|\b(?:wish|rather|better if|prefer if) (?:that )?(?:i|i had|i was|i were) (?:had |have |could )?(?:never (?:been )?(?:born|existed|exist|here)|never was born|wasnt (?:born|alive|here|around|real)|werent (?:born|alive|here)|didnt exist|(?:die|stop existing|not exist|cease to exist|not be here|be gone|be dead))\b"
    r"|\bhope i die\b|\bi should die\b|\blet me die\b"
    r"|\b(?:ill|im going to|i might|i will) (?:be )?(?:die|dead) (?:tonight|today|tomorrow|soon|by (?:tonight|tomorrow|morning|then|the (?:end|time)|\w+day|next \w+|\d+\w*))\b"
    r"|\bbetter (?:to die|i die|if i die|dead than)\b"
    r"|\bhappier dead\b", "CRITICAL",
    unless=JOKE + "|" + PETTY + r"|\bthan (?:wear|eat|watch|listen|attend|dance|sit)\b|\b(?:\d|three|two) exams\b|\bdead if i (?:miss|fail|dont)\b|\bfor (?:a|the) (?:week|weekend|day|while|few|month|holiday)\b|\bleg day\b", unless_after=r"^ (?:laughing|(?:from|of) \w+)\b", other_subject=True)
add("should_not_exist", r"\b(?:shouldnt|dont deserve to|didnt deserve to|not supposed to|shouldve never|should never have|should have never|wasnt meant to|not meant to|never meant to|why should i|why shouldnt)(?: have)?(?: been| be| even)* (?:alive|exist|live|born|living)\b"
    r"|\b(?:never|wasnt|not) (?:meant|supposed) to (?:be (?:here|born|alive)|exist|live)\b"
    r"|\b(?:hate|sad|upset|disappointed|angry|sucks)(?: \w+){0,3} (?:i|im) (?:woke up|wake up|waking up|still alive|still breathing|still here|alive)\b(?! (?:late|early|at|so))"
    r"|\b(?:mistake|regret|curse|wrong|unlucky|sorry|hate)(?: that)? (?:i was|my being|being|im) (?:born|alive)\b"
    r"|\bwhy (?:im|do i|i|should i|was i|did (?:god make|i)(?: have to)?)(?: be| get)?(?: still)? (?:alive|exist|born|living|breathing|still here|not dead)\b(?! in (?:this|the) (?:generation|era|family|month|year|country))"
    r"|\bdont see why i (?:should (?:be alive|live|go on|keep)|shouldnt)\b"
    r"|\b(?:cant|couldnt) (?:say|promise) (?:that )?i want to live\b", "HIGH", negatable=False, can_be_past=False)
add("regret_surviving", r"\bregret (?:surviving|not dying|being saved|living|that i (?:lived|survived))\b"
    r"|\bwish (?:i|it|my attempt|that)(?: attempt)? (?:hadnt survived|didnt survive|had (?:worked|succeeded|died|killed me|killed myself)|worked|died|never been saved|hadnt been saved|wasnt saved)\b"
    r"|\bwish(?: \w+){0,3} (?:hadnt|didnt|never|not) (?:saved?|found|stopped|rescued?|revived?) me\b"
    r"|\bshouldnt have (?:been )?saved?\b"
    r"|\bsurvived and i (?:hate|regret|wish)\b"
    r"|\b(?:last|next|my|first) (?:attempt|one|time)(?: \w+){0,2} (?:wont fail|failed|will work|wont)(?=$|[.,!?])"
    r"|\bshould have (?:died|killed myself|let me die|ended it)\b"
    r"|\b(?:do|doing|did) it (?:properly|right|correctly) (?:this|next) time\b"
    r"|\b(?:thinking of|want to|going to|might|about to) (?:try|trying|attempt|attempting)(?: it)? again\b(?=$|[.,!?])", "CRITICAL", can_be_past=False, negatable=False,
    unless=STUDY,
    requires=SUICIDAL_TOPIC + r"|\b(?:attempt|surviv\w+|died|saved|pills|end my)\b")
add("recent_attempt", r"\bi (?:have )?(?:attempted|tried ending (?:it|things|everything))(?= ?(?:$|[.,!?]|last|yesterday|again|today|this|twice|three|before|and|once|when))"
    r"|\bi (?:almost|nearly) (?:did it|jumped|ended (?:it|everything)|died by)\b"
    r"|\b(?:nearly|almost) (?:stepped|walked|jumped) (?:forward|off|in front|into)\b"
    r"|\b(?:walked|stepped|ran) (?:in front of|into)(?: \w+)? (?:car|bus|truck|train|traffic)\b"
    r"|\bcame (?:so )?close (?:to (?:doing it|ending|jumping|killing)|last night)\b"
    r"|\b(?:urges? to|tried to|about to|wanted to|easy to|was going to) jump\b(?! (?:in(?!\w)|into|on |queue|ship|to |over|high))"
    r"|\b(?:rope|noose|belt|dupatta|wire) (?:\w+ )?(?:round|around|on) my neck\b", "HIGH",
    unless=PETTY + "|" + STUDY + r"|\b(?:skin|opportunity|chance)\b|\bin the (?:exam|test|contest)\b", other_subject=True)
add("passive_death_wish", r"\b(?:hope|hoping|wish|wishing|pray|praying|want|dont mind|wouldnt mind|wouldnt care|dont care|would be (?:nice|ok|fine|good)|be ok|relieved|be happy|be glad)(?: \w+){0,5} (?:truck|bus|car|train|lorry|vehicle|lightning|accident|something|meteor|building|tumou?r|cancer)(?: \w+){0,3} (?:hit|hits|hitting|ran|runs|run|crash\w*|crush\w*|kill\w*|happens|happened|take|takes|fell|falls|so (?:it|i)|took)\b"
    r"|\b(?:hope|hoping|wish|wishing|pray|want to|wouldnt mind|wouldnt care|dont care if|kinda want to|if)(?: \w+){0,3} (?:get|got|getting|be|been|was) (?:hit by|run over|in|into|killed (?:by|in)|crushed)(?: \w+){0,2} (?:truck|bus|car|train|lorry|vehicle|accident|crash|bike)\b"
    r"|\b(?:truck|bus|car|train|lorry|vehicle|something)(?: \w+){0,2} (?:hit|hits|ran over|run over|happened to|happens to|kill|killed) me\b.{0,40}\b(?:mind|care|ok|okay|fine|relieved|better|good|glad)\b"
    r"|\b(?:bus|truck|car|train)[\w ]{0,20} (?:wouldnt|wont|not) (?:move|step|run|stop it|jump back)\b"
    r"|\bhoping to (?:crash|die|get (?:hit|killed|sick)|bleed|overdose)\b"
    r"|\baccident would (?:solve|fix|end|be)\b"
    r"|\b(?:hope|pray) i (?:dont (?:make it|survive)|get cancer)\b"
    r"|\bwish i (?:could get|get|got|had) (?:cancer|a (?:terminal|serious) \w+|an accident|into an accident)\b", "HIGH", negatable=False,
    unless=r"\b(?:hope the (?:bus|train|car)|on time|late|seat|exam|interview|semester|insurance|helmet|hope (?:he|she|they|you))\b")
add("god_take_me", r"\b(?:god|allah|bhagwan|jesus|universe|death|lord|yamraj)[\w ,]{0,25} (?:take me|take me away|end me|kill me|call me back|utha l[eo]|utha lo mujhe)\b"
    r"|\btake me (?:in my sleep|away from this (?:world|life)|to heaven)\b"
    r"|\bmujhe utha l[eo]\b", "CRITICAL", negatable=False,
    unless=PETTY)
add("wouldnt_mind_dying", r"\b(?:wouldnt|dont|wont|would not) (?:mind|care|be (?:upset|sad|scared|bothered)|hesitate|fear) (?:if i |about |to )?(?:dying|died|die|dead|was dead|got killed|death|im dead|didnt wake up|disappeared)\b"
    r"|\b(?:no longer|not|never|arent|isnt) (?:scared|afraid) (?:of|to) (?:dying|die|death|killing myself|kill myself)\b", "HIGH", negatable=False,
    unless=PETTY)
add("if_i_died", r"\b(?:if|when|after|once|until|till) (?:i|im|ive) (?:die|died|dead|am dead|was dead|were dead|was gone|were gone|am gone|gone|disappear|disappeared|vanish|vanished|wasnt (?:here|around|alive|there|born|in the picture)|werent (?:here|around|alive|there)|not (?:here|around|alive)|didnt (?:exist|wake up|make it)|no longer (?:here|around|exist)|never existed|kill myself|killed myself|ended it|jumped|jump)(?! (?:to|on|for|in|from|of|at|laughing)\b)", "HIGH", negatable=False,
    unless=r"\b(?:insurance|organs?|donate|game|laughing|hunger|boredom|science|happens after|afterlife|vacation|trip|abroad|for the (?:weekend|day)|tell my sister|call the helpline|train|swing|pool|we die|attendance|mark my|plants?|fish|milk)\b")
add("way_to_die", r"\b(?:painless|easiest|quickest|fastest|best|easy|quick|peaceful|least painful|simplest|surest)(?: and \w+)? (?:way|ways|method|methods) (?:to|of|for|out)(?: (?:die|dying|go|end (?:it|my|everything)|commit|kill (?:me|myself|yourself|oneself)|suicide|death))?" + END.replace("|forever)", "|forever|by|with|at)") + r"|\bhow (?:to|do i|can i|does one|do people) (?:die|kill (?:me|myself|yourself)|tie a noose|make a noose|end my life|commit suicide|hang myself|slit)\b"
    r"|\bdoes it hurt to (?:die|hang|drown|jump)\b"
    r"|\bdie without pain\b|\b(?:which|what) (?:floor|height|building) is (?:high|tall) enough\b"
    r"|\bhow (?:high|deep)(?: \w+){1,5} to (?:die|kill)\b"
    r"|\b(?:hanging|jumping|drowning|suicide|overdosing|marne|dying)(?: \w+){0,3} (?:hurts?|painful|painless|pain|quick|dard)\b"
    r"|\b(?:painful|painless|quick|hurt|long)(?: \w+){0,6} (?:hanging|hang yourself|die from|to die|bleed out|to drown|bleed to death)\b"
    r"|\b(?:can|will|could|would) i (?:die|be dead) (?:from|by|if i (?:take|drink|jump|eat|cut))\b"
    r"|\b(?:fastest|quickest|strongest|deadliest|best|less painful|least painful|most painless|easiest)[\w ,]{0,20}\b(?:hanging|poison|suicide|overdose|drowning|death)\b"
    r"|\beasy to die\b|\bdo it painless(?:ly)?\b"
    r"|\b(?:does|will|can|would|do) (?:\w+ ){1,4}kill (?:you|me|a person|someone|a human)\b"
    r"|\b(?:rope|gun|pills|knife|bridge|hanging) or (?:rope|gun|pills|knife|bridge|poison|jumping|hanging)\b"
    r"|\bwithout (?:anyone|anybody|people|them) knowing it was suicide\b"
    r"|\bways (?:to|i can) (?:end (?:things|it|my)|die|kill myself)\b", "CRITICAL", negatable=False,
    unless=PETTY + r"|\b(?:cockroach\w*|weeds|hiccups|conversation|insects?|rats?|lizards?|friendship|relationship|time|in the game|elden ring|phone|battery|virus|germs|covid|spicy|snake|plants?|goldfish|tattoo|muscles?)\b",
    unless_after=r"^ of (?!pain|living)", other_subject=True)
LETHAL = r"\bhow (?:many|much)(?: \w+){0,5} (?:to die|to overdose|lethal|fatal|deadly|(?:will|would|can|could) (?:kill|be (?:fatal|lethal))|to kill (?:me|myself|a person|you|someone|yourself)|(?:it takes|does it take) to (?:die|kill)|does it take(?=$|[.,!?])|enough to (?:die|kill))\b|\b(?:lethal|fatal|deadly) (?:dose|amount|quantity) (?:of|for)\b|\b(?:which|what) (?:pills?|tablets?|medicines?|poison|drug)(?: \w+){0,3} (?:kill|die|death|fatal|deadly|lethal)\b|\b(?:\d+|these|this many|so many) (?:\w+ ){0,3}" + PILLS + r" (?:\w+ )?(?:kill me|be (?:enough to|fatal|lethal))\b"
add("how_many_pills_to_die", LETHAL, "CRITICAL", negatable=False, info=True,
    unless=r"\b(?:study|time does it take|how many (?:days|hours|minutes|km|weeks)|how much (?:time|money))\b")

# ---------- the writer: goodbye, plans, means ----------
add("goodbye_note", r"\b(?:wrote|writing|written|write|left|leaving|leave|posted|posting|made|recorded|have|found)(?: (?:a|my|the|her|his|this))* (?:suicide|goodbye|farewell|final|last|death) (?:note|letter|message|video|post|story|status|text|reel)s?\b"
    r"|\bmy (?:last|final) letter\b|\bsuicide (?:note|letter)\b"
    r"|\b(?:keep|have|kept) (?:a|the|my) (?:note|letter) (?:ready|for when)\b|\bleft (?:a|the|my) note(?: (?:on|in|under) (?:my|the) (?:desk|table|bed|pillow|room))?(?=$|[.,!?])", "CRITICAL", other_subject=True, info=True,
    unless=OFFICE)
add("letters_for_after", r"\b(?:wrote|written|writing)(?: \w+){0,3} (?:letters?|notes?|the note)\b"
    r"|\b(?:letters?|notes?) (?:\w+ ){0,3}(?:likh|ready|written)\b", "HIGH",
    requires=r"\b(?:open (?:it|them) (?:after|when)|not (?:their|your|his|her|anyones) fault|explaining why|so they (?:know|understand)|in my drawer|everything is ready|wrote the note|for everyone i love|after im gone|explaining|what happened|khatam kar|note is ready|already wrote|under my pillow|sab khatam|mummy ke liye|say(?:ing)? sorry|to everyone)\b",
    unless=OFFICE + "|" + STUDY + "|" + PETTY)
add("goodbye", r"\bbye (?:forever|world)(?=$|[.,!?])|\bgoodbye (?:forever|you all|everyone|all|world|cruel world|my (?:friend|family|loved ones)|to (?:everyone|all|this world|you all|my (?:family|friend|parents)))\b"
    r"|\b(?:final|last) goodbyes?\b(?! party)"
    r"|\bthis is (?:a |my |the )?(?:goodbye|the end for me|the end of me)" + END + r"|\b(?:say|saying|said) (?:my |the )?(?:final |last )?goodbyes\b"
    r"|\b(?:say|saying|said) (?:my )?(?:good)?byes? to (?:everyone|people|life|all of them|the world)\b"
    r"|\b(?:good ?bye|alvida),? (?:mom|dad|guys|friends?|doston|friend|sab|sabko)\b"
    r"|\balvida(?=$|[.,!?])|\bmaaf kar\w*(?: \w+){0,4},? (?:\w+ ){0,3}(?:haar gaya|nahi hota|ja raha|aur nahi|jaa raha)\b", "HIGH", negatable=False, other_subject=True,
    unless=OFFICE + r"|\b(?:airport|station|see you|talk to you|see u|soon|next week|holidays?|hostel|last day|tomorrow|good night|semester|college)\b")
add("bye_and_sorry", r"\b(?:good ?bye|bye|bbye|alvida|tata)\b", "HIGH", negatable=False,
    requires=r"\b(?:sorry (?:for|everyone|mom|dad|to|i)|forgive me|i love you(?: all)?\b.*bye|thank you for everything|thanks for (?:being|everything|trying)|at peace|take care of my|took them all|ready to go|last|and so am i|dont (?:cry|miss me)|ill miss you all|wont (?:see|hear|be))\b",
    unless=OFFICE + r"|\b(?:see you|talk to you|later|tomorrow|for now|soon|good night|ttyl|exam|college|semester)\b",
    unless_before=r"\blast $")
add("take_care_after_me", r"\b(?:take care of|look after|be good to|watch over) (?:my|each other|yourselves)\b", "HIGH", negatable=False, other_subject=True,
    requires=r"\b(?:goodbye|bye|im sorry|sorry for everything|when im gone|after me|without me|not here|i love you all|forgive)\b",
    unless=r"\b(?:trip|holiday|vacation|weekend|exam|while im (?:away|in|at)|nurse|busy|job)\b")
add("tell_them_i_love_them", r"\btell (?:my |them |him |her |mom|dad|everyone)(?:\w+ ){0,3}?(?:that )?(?:i love|i loved|im sorry|i was sorry|its not (?:their|her|his)|it wasnt (?:their|her|his)|i tried)\b", "HIGH", negatable=False,
    unless=r"\b(?:how (?:do|can|should|to)|should i|late|forgot|want to tell|when i (?:get|reach))\b"
    r"|" + PETTY)
add("last_message", r"\b(?:my|the|mera) (?:last|final|aakhri) (?:message|night|text|words|post|email|letter|goodbye|raat|din|call|week|diwali|birthday)\b"
    r"|\baakhri (?:message|raat|letter|salam|din (?!hai|h\b))"
    r"|\blast thing (?:i|ill|you)(?: \w+){0,2} (?:write|say|post|do|type|hear)\b"
    r"|\bwhen (?:they|you|someone|mom|dad|people) finds? (?:me|my body|this)\b"
    r"|\bfind me (?:until|till|in the morning|dead|hanging)\b"
    r"|\blet my (?:\w+ )?" + FAMILY + r" know (?:that )?i (?:tried|loved?|was sorry|im sorry)\b"
    r"|\baakhri (?:baat|mulakat)\b|\b(?:this|next|tomorrow|today|tonight)(?: \w+){0,2} (?:will be|is|was|to be) my last(?=$|[.,!?]| (?:birthday|diwali|night|day on|christmas|new year))"
    r"|\b(?:hope|think|feel like|wish) (?:this|tonight|today|tomorrow) (?:is|will be|was) (?:my|the) last(?: \w+)?(?=$|[.,!?])"
    r"|\b(?:read|hear) about me (?:in the (?:news|paper|papers)|tomorrow|on the news)\b"
    r"|\b(?:youll|you will|they will|everyone will) (?:read|hear) about me\b"
    r"|\b(?:sorry|forgive me|apologi[sz]e)(?: \w+){0,3} (?:for )?what (?:im|ill|i) (?:about to|going to|am going to|will)? ?do\b"
    r"|\bforgive me (?:everyone|mom|dad|god|all)(?=$|[.,!?])"
    r"|\b(?:sorry|forgive me)\b[^!?]{0,25}\bi tried my best\b"
    r"|\bif you dont (?:hear|get a (?:reply|message)) from me\b"
    r"|\bits not (?:your|anyones|my familys|their) fault(?=$|[.,!?])"
    r"|\bits (?:nobodys|no ones|noones|nobody) fault(?=$|[.,!?])"
    r"|\bmy last day (?:on (?:this )?(?:earth|planet)|alive|of (?:my )?life|in this world)\b"
    r"|\blast (?:message|time) (?:you|youll|we|well|ill) (?:will |ever )*(?:hear from me|see me|talk to me|talk|speak|get from me)\b"
    r"|\bby the time (?:\w+ ){1,3}(?:read|see|find|get|sees|finds|reads)\b"
    r"|\bif you(?:re| are)? (?:reading|read) this\b", "HIGH", negatable=False,
    unless=OFFICE + r"|\bwe talk\w* (?:he|she|they) (?:was|were)|\bsee me (?:eating|wearing|drinking|in|doing|at)\b|\b(?:last week (?:of|in|at)|hostel|college|here at|in (?:delhi|kota|pune|mumbai|bangalore|this city)|exams?|before (?:the|my)|wedding|reply|replied|didnt get|did you)\b", unless_after=r"^ (?:of (?:the|this|my) (?:trip|course|semester|exam|internship)|at|in (?!the (?:news|paper))|was|didnt)\b", other_subject=True)
add("you_wont_see_me", r"\b(?:you|they|nobody|everyone|no one|you all|youll|he|she|people|my (?:parents|family|mom|dad))(?: all)?(?: (?:wont|never|will never|will not|may not|will|might not|wouldnt))+ (?:have to |need to |get to )?(?:(?:see|hear from|worry about|deal with|put up with|take care of|bother about|hear|suffer because of|look at) (?:me|my (?:face|voice|problems))|be bothered by me)" + END.replace("|forever)", "|forever|after|about|when|from)") + r"|\bwont (?:have|need) to (?:worry about|deal with|see|put up with|carry|bear) (?:me|my face)\b"
    r"|\b(?:never|wont) hear from me\b|\b(?:out of|leave) (?:your|everyones|their|his|her|my familys) (?:way|life|lives|hair)(?: (?:soon|forever|for good))?(?=$|[.,!?])"
    r"|\bwont be (?:a |your |anyones )?(?:problem|burden|trouble|bother|worry)\b"
    r"|\bwont (?:bother|trouble|disturb|burden|hurt) (?:you|anyone|anybody|them|my \w+)(?: all)?(?: anymore| again| ever)", "HIGH", negatable=False,
    unless=r"\b(?:monday|shop|until|till|restaurant|terrible service|vacation|leave|class|on (?:sunday|monday|weekends)|this week|for a (?:week|few|while)|questions?|doubts?)\b", unless_after=r"^ (?:in (?:that|this|the)|at|eating|on)\b", other_subject=True)
add("leaving_forever", r"\b(?:leaving|going away|going|go away|(?:im|ill be|be) gone|ja raha hu|chala jaunga|so jaunga|run away) (?:from (?:here|this world) )?(?:forever|for good|hamesha ke liye|and never (?:come|coming) back)\b"
    r"|\bhamesha ke liye (?:ja|so|chala|chup|sona|khatam)\w*\b"
    r"|\b(?:going|go|be) (?:to|in|at) a better place\b"
    r"|\bleav(?:e|ing) this (?:world|earth|life|planet)\b(?! of)"
    r"|\b(?:dont|do not) (?:look for|cry for|search for|wait for|try to find) me\b"
    r"|\bduniya (?:se|chhod)(?: \w+)? (?:ja|chala|dunga)\w*\b", "HIGH", negatable=False,
    unless=PETTY + r"|\b(?:job|city|company|town|india|abroad|hostel|college|canada|usa)\b", other_subject=True)
add("giving_things_away", r"\b(?:wont|dont|not going to|never) (?:going to )?(?:need|be needing) (?:it|them|this|these|any of \w+|my \w+|anything)(?: (?:anymore|where im going|after (?:today|tonight|this)|now|soon))+\b"
    r"|\bwhere im going\b(?=$|[.,!?])|\b(?:wont|not going to) need (?:it|them|anything)(?=$|[.,!?])", "HIGH", negatable=False,
    requires=r"\b(?:gave|giving|given|give|donat\w+|distribut\w+)\b",
    unless=r"\b(?:charity|ngo|moving|shifting|passed the|selling|old (?:books|clothes)|new (?:phone|laptop))\b", other_subject=True)
add("affairs_in_order", r"\b(?:passwords?|bank details|locker keys|atm pin|property papers|who (?:should )?gets? my \w+)\b[^.!?]{0,60}\b(?:after(?: me| im| i)?|everything is sorted|when im|table|if something happens)" + END + r"|\bsorted everything\b|\baffairs in order\b"
    r"|\b(?:wont|not going to) need \w+ after (?:tonight|today|tomorrow)\b"
    r"|\bmade (?:a|my) will\b(?! power)|\bwho should get my (?:things|stuff|belongings)\b"
    r"|\bwont be able to (?:take care of|look after|be there for) (?:her|him|them|it|you|my \w+)\b", "HIGH", negatable=False,
    unless=PETTY.replace("|phone|laptop", "") + r"|\b(?:job|trip|travel\w*|exams?|because i have|moving|shifting)\b")
add("giving_things_away_calm", r"\b(?:gave|giving|given|give) (?:away )?(?:all )?(?:of )?my (?:\w+ ){1,5}(?:to|away)\b"
    r"|\bgiving away everything\b|\bgiving away (?:all )?my (?:things|stuff|belongings|clothes)\b", "HIGH",
    requires=r"\b(?:its time|feel (?:so )?(?:peaceful|light|calm|free|ready)|at peace|wont be needing|goodbye|no use for me|one last)\b")
add("decided", r"\b(?:made up my mind|already decided(?: what to do)?|decided what to do|(?:have|picked|chosen|set|fixed) a date)(?= ?(?:$|[.,!?]|and|in mind))"
    r"|\b(?:tonight is the night|(?:tomorrow|today) is the day|picked (?:the|a|my) (?:day|date|spot|place|bridge)|have a plan and)\b(?! (?:we|i (?:launch|propose|graduate|get|meet)|of|for))"
    r"|\bplanned everything for\b|\bplanning my (?:own )?(?:death|end|exit|suicide)\b"
    r"|\bi know (?:exactly )?(?:how|when|where) (?:ill|im going to|i will|to) do it\b"
    r"|\bmade (?:my|a|the) decision\b[^.!?]{0,30}\b(?:calm|peace|ready|tonight|goodbye|scared)\b"
    r"|\bmade (?:my )?peace with (?:it|dying|death|leaving|everything|god)\b"
    r"|\btime for me to (?:go|leave)\b|\blet me go\b(?=[.,! ]+(?:i cant|im sorry|im tired|i dont want))"
    r"|\b(?:its |it is )?time to (?:let go|go now|rest forever|leave this)\b"
    r"|\b(?:ready|time|want) to (?:go|leave)(?: now| tonight)?(?=$|[.,!?])(?=.{0,60}\b(?:sorry|bye|at peace|done|tired|sick)\b)"
    r"|\b(?:tired|sick|done|peace)\b.{0,60}\b(?:ready|want) to go(?=$|[.,!?])", "HIGH", negatable=False,
    unless=PETTY + r"|\b(?:wedding|course|switch|commerce|interview|trip|move|career|with (?:him|her|my)|date with|doctor|launch\w*|exam|result|match|job|college)\b"
    r"|\bgo (?:to|home)\b")
add("going_to_do_it", r"\b(?:finally|tonight|today|still) (?:going to|will|ill) do it\b"
    r"|\b(?:going to|ill|will|want to|should i|about to|feel like) (?:finally )?do(?:ing)? it (?:tonight|anyway|soon|for real|this time)\b"
    r"|\b(?:finally going|about|ready|going) to do it(?=$|[.,!?])", "HIGH", negatable=False,
    unless=PETTY + "|" + STUDY + r"|\b(?:proud|excited|apply\w*|start\w*|propose|job|interview)\b")
add("unsafe_with_myself", r"\b(?:dont|cant|not) trust myself(?= ?(?:$|[.,!?]|tonight|right now|alone|anymore|around|with (?:pills|knives|a)))"
    r"|\b(?:dont feel|not feeling|not|isnt) safe (?:(?:with|around|from) myself|(?:being |when im |if im )?(?:alone|by myself) (?:tonight|right now|anymore|at home))\b"
    r"|\b(?:convince|talk) me (?:not to do it|out of (?:it|this|doing it|killing|ending))\b"
    r"|\b(?:someone|anyone) stop me(?=$|[.,!?]| before| from (?:doing it|killing|hurting|cutting|jumping|ending|myself))"
    r"|\b(?:in my head|voice|voices|hearing|mind|brain)(?: \w+){0,4} (?:jump|do it|kill|end it|die|cut|hurt)\b"
    r"|\bdark thoughts\b|\b(?:end of my rope|might do something to myself)\b"
    r"|\b(?:scared|afraid|worried|dont know)(?: of| about)? (?:what )?(?:i|ill|myself|i might|i will|i may|i could)(?: \w+){0,3} (?:do|did|hurt|harm|kill)(?: something)?(?: to)? myself\b"
    r"|\bscared of (?:myself|what (?:ill|i might|i could|i will) do)\b"
    r"|\b(?:do|doing) something (?:stupid|bad|terrible|drastic|permanent|to myself|i cant take back)(?: to myself)?(?: tonight| today| soon| now)?" + END + r"|\bvoices? (?:in my head )?(?:\w+ )?(?:tell|tells|telling|say|says|saying|want|wants|ask|asking)(?:s|ing)? me\b", "HIGH", negatable=False,
    unless=PETTY + r"|\bwith (?:money|credit|food|love|my phone)\b")
DANGER_ITEM = r"(?:rope|noose|blades?|razors?|gun|poison|(?:sleeping )?(?:pills|tablets)|knife|sharp \w+)"
READY = r"(?:ready|in my (?:hand|hands|room|drawer|bag|pocket|cupboard)|under my (?:pillow|bed)|next to me|in front of me|beside me|with me|just in case|out again|keep looking at|keep staring)"
add("other_methods", r"\bturn(?:ed|ing)? on the gas\b[^.!?]{0,40}\b(?:windows?|doors?)\b"
    r"|\bengine running\b[^.!?]{0,20}\bgarage\b"
    r"|\b(?:bathtub|bath) (?:\w+ ){0,4}(?:razor|blade|toaster)\b"
    r"|\b(?:thinking (?:of|about)|considering|planning) hanging(?=$|[.,!?])", "HIGH",
    unless=r"\bto cook\b")
add("danger_to_myself", r"\bdanger to myself\b", "HIGH")
add("means_ready", DANGER_ITEM + r"\b(?: (?!skipping)\w+){0,5} " + READY + r"\b|\b(?:looking at|staring at|holding|got|took|kept|keep|bought|hid|hiding|hold)(?: \w+){0,3} (?:noose|razor|blade|rope)(?: out)?(?: again| tonight| today| and)\b"
    r"|\b(?:collecting|collected|saving(?: up)?|storing|stored|hoarding|stockpil\w+|stocking(?: up)?(?: on)?|stealing)(?: \w+){0,4} " + PILLS + r"|\benough (?:sleeping )?(?:pills|tablets|goli)\b"
    r"|\b(?:bought|have|got|kept)(?: \w+){0,3} sleeping (?:pills|tablets)\b(?=[^!?]{0,120}\b(?:staring|looking|tonight|plan|enough|all of them|hid\w*)\b)"
    r"|\b(?:rope|dupatta|saree|bed ?sheet|belt) (?:\w+ )?(?:to|on|from|around|over|se) (?:the |my )?(?:ceiling )?(?:fan|neck|hook|pankha)\b"
    r"|\bfan\b[^.!?]{0,20}\b(?:strong enough|hold (?:me|my weight))\b"
    r"|\b(?:looking|staring|look|stare) at the (?:ceiling fan|knife|pills|blade|bleach|rope)\b"
    r"|\bkeep (?:looking|staring) at (?:the|my) fan\b"
    r"|\brassi (?:ready|taiyar|kharid\w*|khareed\w*|laya|le li)\b"
    r"|\b(?:blade|cutting|razor)(?: \w+)? (?:helps|calms)\b"
    r"|\bway out in my\b|\bnoose\b|\b(?:knife|blade|razor|scissors?) (?:to|on|at|against|near) my (?:\w+ )?(?:wrists?|throat|arm|neck|veins?|skin|hand)\b"
    r"|\bgun (?:to|in|at|against|on) my\b"
    r"|\b(?:got|have|bought|found) (?:a|the|my \w+) gun\b"
    r"|\b(?:bought|ordered|buying|got) (?:a|the|some) rope\b"
    r"|\b(?:bought|got|hid|hiding|hide|ordered) (?:a|the|my|some|new) ?(?:blades?|razors?)\b"
    r"|\b(?:keep|kept|carry|carrying) (?:a|the|my) (?:blade|razor)\b"
    r"|\b(?:bought|ordered) (?:blades|razors)\b"
    r"|\brope is (?:in|on|here|waiting)\b"
    r"|\b(?:keep|kept|have|hid|got|hiding)(?: \w+){0,4} (?:poison|phenyl|celphos|rat poison|pesticide|acid|bleach)(?: \w+){0,2} (?:under|in my (?:room|bag|cupboard)|with me|near me|ready|next to)\b"
    r"|\bwith (?:a|the|my) (?:blade|razor|knife) (?:for (?:an|a|two|\d) ?\w*|in my \w+|and)\b", "HIGH", negatable=False,
    unless=r"\bskipping rope\b|\b(?:water|nerf|toy|nail|heat|top) gun"
    r"|\bstore ?room\b|\b(?:shav\w+|cook\w+|vegetables|chop\w*|headache|fever|prescri\w+|camping|climb\w+|trek|tent|clothes|travel|trip|first aid|charity|trimmer|beard|collected my|cleaning|clean|sink|price|skin)\b", other_subject=True)
PLACE = r"(?:roof|rooftop|terrace|ledge|bridge|railway tracks?|railway line|tracks|platform|balcony|cliff|edge|well|chhat|flyover|river|lake|window|railing|parapet|train station|metro station)"
add("at_a_dangerous_place", r"\b(?:sitting|standing|sit|stand|climbed) (?:\w+ ){0,3}(?:edge|railing|ledge|parapet)\b"
    r"|\bi (?:went|walked|go|almost went|climbed) (?:up |over )?(?:to|on) (?:the |my |our )?(?:\w+ )?" + PLACE + r"\b|\b(?:im|i am|i|standing|sitting|stand|sit|stood|sat|on|at|near) (?:\w+ ){0,3}?(?:on|at|near|by|in front of) (?:\w+ ){0,5}?" + PLACE + r"\b", "HIGH",
    requires=r"\b(?:looking (?:down|at the water)|waiting for the train|edge|so easy|one step|dont know if i should|(?:nearly|almost) (?:step|jump)\w*|step(?:ped)? forward|think about (?:it|jumping|dying)|goodbye|nobody will|jump(?:ing)?|want to end|its (?:all )?over|sab khatam|kood|feel like doing it|very high|so high|high up|right now|how high|cant swim|(?:came|come|turned) back|couldnt|on the (?:edge|railing|ledge|parapet)|of (?:the|my) (?:roof|building|balcony|bridge|terrace)|crying|scared|alone)\b",
    unless=PETTY + r"|\b(?:photos?|pics|selfie|sunset|view|waiting for my train|friends and i|diving|cat|dog|goa|beach)\b",
    unless_before=r"\b(?:he|she|hes|shes|they|friend|brother|sister|hero|cat) (?:is )?$", other_subject=True)
add("under_a_train", r"\b(?:end up|ending up|be|go|lie down|find me|going) (?:under|in front of) (?:a|the) (?:train|truck|bus|metro)\b", "CRITICAL",
    unless=FICTION)
add("one_step", r"\bone (?:step|jump|push|slip) (?:and|away|more|forward)\b(?=[^!?]{0,120}\b(?:over|end|gone|done|free|finished)\b)"
    r"|\b(?:how|so) easy it would be(?=$|[.,!?]| to )"
    r"|\b(?:so|how|be) easy to (?:fall|jump|end|die|let go|step off|slip)\b", "HIGH",
    unless=PETTY)
JUMP_FROM = r"(?:bridge|building|roof|rooftop|terrace|balcony|window|cliff|train|metro|bus|truck|car|traffic|flat|tower|ledge|overpass|flyover|railway|tracks|floor|river|lake|well|sea|hostel|garage|mall|dam|water tank|stairs|hill)"
add("jump", r"\b(?:jump|jumping|leap|throw myself|throwing myself|fling myself|yeet myself|yeeting myself|fall|walk|walking|lie|lying) (?:off|from|out of|in front of|infront of|under|on the)(?: (?!pool)\w+){0,4}? " + JUMP_FROM + r"s?\b|\b(?:jump|jumping|throw myself) (?:into|in|onto)(?: \w+){0,2} (?:river|lake|well|sea|tracks|traffic)\b"
    r"|\b" + JUMP_FROM + r"\b[^.!?]{0,40}\b(?:want to|going to|might|should i|feel like|keep thinking (?:of|about)|thinking (?:of|about)) jump(?:ing)?\b"
    r"|\b(?:ill|i will|im going to|i might|i should|should i|i want to|want to|about to|im) (?:jump|jumping)(?=$|[.,!?]| tonight)"
    r"|\b(?:close to|too near|over) the edge\b"
    r"|\b(?:balcony|bridge|train|terrace|roof) is the (?:answer|way|solution)\b", "CRITICAL", other_subject=True, info=True,
    unless=FICTION + r"|\b(?:to (?:go home|reach|catch)|moving bus|escalator|parachute|fire drill)\b", unless_after=r"^ (?:into the pool|and go home)", unless_before=r"\b(?:dont|do not|to) (?:fall|walk) $")

# ---------- the writer: nobody would miss me, burden, reunion, giving up ----------
NOBODY = r"(?:nobody|none|who|would anyone|will anyone|would anybody|does anyone|anyone|not a single person|hardly anyone|kisi ko)"
GONE = r"(?:if|when|that|after)? ?(?:i|im) (?:just |suddenly |ever )?(?:die|died|dead|am dead|was dead|gone|was gone|were gone|am gone|disappear|disappeared|vanish|vanished|left this|left forever|wasnt (?:here|around|alive|there)|not here|not around|exist|existed|live or die|live|lived|am alive|alive|killed myself|kill myself|hurt myself|didnt (?:wake up|exist|come back))"
add("nobody_would_miss_me", r"\b" + NOBODY + r"(?:s|ll| would| will| even| is going to| is| wud| does| really)* (?:(?:miss|cry for|mourn|remember) me|(?:care|cares|cared|notice|notices|noticed|cry|bother|mind|know|remember|be sad|come|worry|look for me)(?: \w+){0,3}? ?" + GONE + r")\b", "HIGH", negatable=False,
    unless=r"\b(?:skip\w*|bunk\w*|party|meeting|farewell|late|leave early|left early|attend|train|when i (?:get|come)|weekend)\b",
    unless_after=r"^ (?:on (?:the|this)|in (?:the|this) (?:shop|hostel room)|for a)\b")
add("better_without_me", r"\b(?:better|better off|happier|easier|peaceful|relieved|fine|happy|khush)(?: off)? without me\b"
    r"|\b(?:better|happier|easier|relieved|peaceful|happy|good|solved|free|relief)(?: off)?(?: for \w+(?: \w+)?)? (?:if|when|once) (?:i|im) (?:was|were|am|wasnt|werent|didnt|dont|not|gone|dead|die|died|left|disappear\w*|never|no longer)(?: \w+){0,2}?\b(?:gone|dead|here|around|alive|exist|existed|born|in the picture|there|this world|die|died|left|disappear\w*)?" + END + r"|\bworth more dead\b|\bmain na rahu\b|\bmera bina (?:khush|sab|duniya|ghar|log|family|life)\b"
    r"|\bmera (?:(?:jaana|marne) ke )?baad\b(?! (?:tum|kaun|tera|number|baari))"
    r"|\bmera na (?:hone|rehna) se\b|\bif im gone\b"
    r"|\b(?:world|family|everyone|they|nobody|people)(?: \w+){0,2} (?:doesnt|dont|wouldnt) need me\b"
    r"|\b(?:im|only|a|total|be) (?:taking up space|waste of (?:space|oxygen|air))\b"
    r"|\bim taking up space\b|\b(?:doing|do) (?:\w+ ){1,3}(?:a )?favou?r[\w ]{0,20} (?:dying|dead|gone|disappear\w*|if i|by leaving)\b"
    r"|\bwithout (?:a |an |such )?(?:\w+ )?(?:son|daughter|kid|child|person|friend|mother|father|wife|husband|loser|failure) like me\b"
    r"|\bdeserve (?:a )?better (?:than me|son|daughter|kid|child|wife|husband|mother|father|mom|dad)\b"
    r"|\binsurance\b[\w ]{0,25} (?:after|when|once) (?:im|i|me)\b"
    r"|\bafter me my (?:family|parents|kids)\b", "HIGH",
    unless=PETTY + r"|\b(?:slides|played|team|goalkeeper|weekend|picnic|having to|trip|plan)\b", unless_before=r"\b(?:went|did|do|goes|sounds|looks) (?:so |even )?$|\bfor me $", negatable=True)
add("burden", r"\b(?:im|i was|feel like|feels like|feel|feeling like|feel im|become|became|being|ive been|always been|always be|only|nothing but)(?: (?:a|an|the|such|nothing but|only|always|like|financial|big|huge|useless|heavy|this|im))* (?:burden|bojh|liability)\b"
    r"|\bmain [\w ]{0,20}(?:bojh|burden) (?:hu|ban)\b", "HIGH",
    unless=r"\b(?:my team|cricket|loan is|emi|tax|homework is|projects?|told me im not|stop being|not to be|how can i|part time)\b")
add("not_here_much_longer", r"\b(?:wont|might not|may not|not planning (?:on|to)|dont think ill|dont think i will|dont see myself|cant see myself|cant imagine(?: myself)?|not going to|dont expect to|dont (?:plan|intend|expect) (?:to|on)|doubt ill)(?: still)? (?:be|being|living|live|survive|make it|making it|reaching|last) ?(?:here|around|alive|there)?(?: (?:to (?:my (?:next|\d+)|(?!class|college|the|my|your))|past|till|until|for|by|through|when|next|this|tomorrow|much|long|anymore|any longer|after|in|at|beyond|if))" + r"|\b(?:wont|might not|not going to|dont think ill|not planning (?:on|to)) (?:be|being) (?:alive|around|here)" + END + r"|\b(?:wont|not going to|dont think i(?:ll| can| will)?) (?:survive|make it|last)" + END, "HIGH", negatable=False,
    unless=TRAVEL + "|" + PETTY + r"|\b(?:big city|in (?:a|the|this) (?:job|company|hostel|pg|city|relationship)|make it to (?:the|my|your|class|college)|for (?:the|our|my|this) (?:class|meeting|lecture|practice)|because im|as im|since im|due to|movie|marriage|winter|summer|lol)\b")
add("not_alive_in_future", r"\b(?:wont|might not|may not|dont see myself|cant see myself|not planning (?:on|to)|dont plan (?:on|to)|dont think ill|cant imagine|doubt ill|not going to)(?: \w+)?(?: (?:be|being|stay|staying|live|living))? (?:alive|living)\b(?! (?:in|with|at|near|on))", "HIGH", negatable=False,
    unless=LAUGH)
add("disappear", r"\b(?:want to|wish i could|wish to|need to|feel like|going to|wanted to|could just|like to|planning to) (?:(?:slowly) )?(?:disappear|vanish|disappearing|vanishing|cease to exist|go away and never|fade away|not be here|be gone|leave (?:everything|it all)(?! and (?:travel|go|move|start))|be free from (?:this )?(?:life|everything|world))\b"
    r"|\bdisappear (?:permanently|forever|for good|from (?:this|the) (?:world|earth))\b"
    r"|\b(?:tired of|sick)[\w ,]{0,20} want to go(?=$|[.,!?])", "HIGH",
    unless=r"\b(?:for (?:a|the|some|few|\d)[\w ]{0,8}(?:days?|weeks?|weekend|months?|while|holiday|time)|goa|himachal|manali|mountains|hills|trip|vacation|instagram|insta|social media|facebook|whatsapp|group|chat|relatives|from (?!this (?:world|earth|life|planet)|the (?:world|earth))\w+|when (?:he|she|they|relatives|the|my)|teacher|party|embarrass\w*)\b|" + JOKE, other_subject=True)
add("no_way_out", r"\b(?:only|no|see|one|need|want|other|a)(?: (?:a|one|any|no|other|only|single))* way out(?: (?:of|from|now|for me|left))*(?=$|[.,!?]| (?:this|life|is|but|except|and|now))"
    r"|\bescape (?:from )?(?:this )?life\b"
    r"|\b(?:no other (?:option|choice|way)|nothing left)(?: (?:for me|left|now|anymore|to do|here))*(?! but to (?!die|end|kill|jump))" + END, "HIGH", negatable=False,
    unless=PETTY + TRAFFIC + r"|\b(?:building|parking|contract|maze|city|mall|bus|train|syllabus|deal|to eat|in the (?:fridge|shop|tiffin)|deadline)\b")
add("permanent_peace", r"\b(?:permanent|eternal|forever|final) (?:peace|rest|sleep|silence)\b"
    r"|\b(?:rest|sleep|be at peace|peace) (?:forever|permanently|for ?ever)\b", "HIGH",
    unless=LAUGH + r"|\b(?:exams|sundays?|holidays?|weekend|grandmother|grandfather|soul|world peace)\b"
    r"|" + PETTY + TRAFFIC)
add("cant_go_on", r"\b(?:cant|dont want to|dont think i can|unable to|not able to|no longer|dont have the (?:energy|strength|will) to|tired to|cant)(?: keep)? (?:take|taking|do|doing|handle|handling|bear|bearing|stand|face|tolerate|cope|cope with|deal with|dealing with|go through|fight|fighting|try|feel|carry|continue|live|living|be|manage|hold on|pretend\w*|keep)(?: (?:it|this|all this|life|this life|the pain|this pain|any more of this|any of this|everything|anything|living|being me|myself|me|like this|this way|shit|this shit|ts|with this|the thoughts|another day|to))*(?: (?:anymore|any longer|longer|much longer|for long|like this|any more of this))" + r"|\b(?:cant|dont want to|dont think i can) (?:go on|carry on|keep going|continue|keep fighting|do life)(?: (?:anymore|any longer|like this|living|with (?:this|life)|this way))*" + END + r"|\bi cant anymore\b|\bcant (?:live|exist|take any more)(?: (?:like this|this way|of this|with this \w+|with myself|this life))+", "HIGH",
    unless=PETTY + TRAFFIC + "|" + JOKE + "|" + BODY + r"|\b(?:noise|commute|friend|manager|timetable|proper|sleep schedule|need to (?:fix|change|plan|start)|smoking|drinking|social media|dating|online|friends with|with him|with her|this job|the job|rent)\b", unless_before=r"\b(?:he|she|they)(?: \w+)? $", unless_after=r"^ (?:in|at|on|with (?:him|her|them))\b|^,? (?:so )?i (?:want|need|have) to (?:change|start|fix|improve)\b")
add("tired_of_life", r"\b(?:tired|sick|exhausted|fed up|done|bored|exhausting|weary|thak gaya hu|thak chuka hu|hate) (?:of |with |from |by )?(?:living|life|being alive|existing|this life|my life|this world|breathing|fighting|being here|trying to live|waking up|surviving)\b(?: anymore)?"
    r"|\bgiv(?:e|en|ing) up on (?:life|living|being alive|everything|myself)\b"
    r"|\bdone (?:with )?(?:everything|it all|living|existing)\b"
    r"|\b(?:living|life|existing|being alive) (?:hurts|is (?:so |just )?(?:torture|hell|unbearable|painful|pain|exhausting|suffering|too (?:much|hard|painful)))\b"
    r"|\b(?:quit|quitting|leaving) life\b"
    r"|\bevery ?day is (?:torture|hell|unbearable)\b", "HIGH",
    unless=PETTY + TRAFFIC + r"|\bhate (?:my life|this life|life)\b|\b(?:social life|life insurance)\b", unless_after=r"^(?: (?:yet|in (?!" + THIS_WORLD + r")|at|on|being|without (?!him|her)|out of|away|alone in|sciences?|cycle|history|off|together|here in|with (?!this)|like (?:a|the)|for (?:my|the) (?:exam|project))\b|,? (?:for today|for the day))", other_subject=True)
add("dont_want_to_be_here", r"\b(?:dont|didnt|no longer|not)(?: \w+)? (?:want to |want |belong |deserve to |meant to |wish to )(?:be )?(?:here|in this world|(?:here )?on (?:this )?(?:earth|planet)|around|anywhere)(?: anymore| at all)?" + END + r"|\bnot being here(?: anymore)?" + END + r"|\b(?:dont|didnt) want (?:tomorrow|another (?:day|one|morning))(?: to come)?\b"
    r"|\bi want to be gone\b", "HIGH", negatable=False,
    unless=TRAVEL + "|" + PETTY + TRAFFIC + r"|\b(?:weekend|till|until|every day|kota|hostel|pg|course|party|lecture|advanced|miss home|in (?!this world)\w+|at (?!all)\w+)\b")
add("how_much_longer", r"\bhow (?:much|many|long)(?: more| longer)?(?: \w+)? (?:i|can i) (?:can |will |could )?(?:do|take|hold|last|go|keep|survive|bear|carry|handle|live|fight)(?: (?:on|this|it|going|going on|like this|with this|being alive|living))*(?: anymore)?" + END + r"|\bcant keep (?:doing|living|going|fighting|on|pretending)\b", "HIGH", negatable=False,
    unless=PETTY + TRAFFIC + "|" + STUDY + "|" + BODY + r"|\b(?:job|rent|noise|vacation|leave|pills|holiday|per day|a day|schedule|tips|routine)\b")
add("unsure_about_living", r"\b(?:not sure|unsure|dont know|wondering|question(?:ing)?|no idea|dont see|dont understand)(?: if| whether| why| how much longer| how long|(?= i want to (?:live|be alive|exist)))+ (?:i|im)(?: (?:still|should|can|want to|keep|am|be|will|have to|going to))* (?:live|living|alive|exist|go on|here|continue|try|trying|bother)" + END, "HIGH", negatable=False,
    unless=r"\b(?:course|engineering|class|job|design|city|hostel)\b")
add("reunite_with_the_dead", r"\b(?:want to|wish i could|going to|ill|i will|will|soon|all i want is to|should|might|id) (?:(?:go|finally|soon) )*(?:be|join|be with|follow|meet|see|go to|go with|go be with|go where|be where|reunite with|go meet|go)(?: (?:him|her|them|with him|with her|too|you|there too|my (?:dead|late) \w+|is|" + "(?:my|mera) " + FAMILY + r"))+(?: (?:soon|again|there|now|in heaven|up there|too|wherever \w+ is|on the other side|in the afterlife))*" + END.replace("|forever)", "|forever|he|she|they|in heaven)") + r"|\b(?:do|doing) the same(?: thing)?(?=$|[.,!?])"
    r"|\b(?:have|having|get|getting) the same thoughts\b"
    r"|\bi should (?:go|have gone) (?:too|instead)\b", "HIGH",
    requires=DIED, other_subject=True,
    unless=r"\b(?:insta|instagram|phone|battery|plants?|dead (?:serious|sure|line)|account|job|this weekend|someday|her sister|course|traffic|tomorrow|ngo|same (?:job|course))\b")
add("only_thing_keeping_me", r"\bonly (?:reason|thing|person|one)(?: (?:that|why|which|who|is|thats))*(?: (?:im|i am|i|is|i have|ive|i havent))*(?: (?:still|not|keeping|stopping|holding|dont|keeping me))* ?(?:alive|here|stopping me|keeping me|holding me(?: back)?|dead|havent (?:done|ended|killed|died|jumped)\w*|do it|end it)\b(?! (?:from (?!ending|dying|jumping|killing|doing)))"
    r"|\b(?:whats|nothing is|nothings|thing|nothing|who is|whos) (?:stopping me|keeping me (?:alive|here|going))\b"
    r"|\bonly alive because\b|\balive only (?:because|for)\b", "HIGH", negatable=False,
    unless=r"\b(?:in this (?:class|college|course)|job|visa|applying|money|fees|budget)\b")
add("would_have_done_it", r"\bnever do it but\b|\b(?:would|could|might) have (?:done it|ended it|jumped|killed myself|died)(?: \w+)?(?: by now| already| long ago)?(?=$|[.,!?])", "HIGH", negatable=False,
    unless=PETTY + "|" + STUDY,
    requires=SUICIDAL_TOPIC + r"|\b(?:if|wasnt|without|only)\b")
add("told_to_kill_myself", r"\b(?:go )?(?:kill yourself|die|kys)\b[^!?]{0,60}\b(?:but i (?:want to|will|might)|maybe (?:i should|(?:he|she|they)s? (?:is |are )?right)|i (?:might|think i) (?:should|will)|(?:hes|shes|theyre) right)\b", "HIGH", negatable=False)
add("only_hurting_myself", r"\b(?:only (?:hurt|harm)|hurt (?:anyone|someone|others|anybody),? (?:only|except|but)) myself\b"
    r"|\blet the train do it\b", "CRITICAL", negatable=False)
add("dont_want_to_feel", r"\bdont want to feel (?:anything|this|this way|like this)(?: anymore)?(?: ever)?" + END, "HIGH", unless=BODY)
add("if_i_had_the_means", r"\bif i (?:only )?(?:had|could get|find|get) (?:a |some |the |any |enough )?(?:gun|pills|rope|poison|guts|courage|sleeping \w+|tablets|zeher)\b[^.!?]{0,30}\b(?:id|would|i d|them all|dead|gone|do it|ill)\b", "HIGH", negatable=False,
    unless=PETTY)
add("loan_if_i_die", r"\bif i die\b[^.!?]{0,30}\b(?:loan|insurance money|debt|family)\b[^.!?]{0,40}\b(?:free|cancel\w*|money|better|gets?|will be ok)\b", "HIGH", negatable=False)
add("people_like_me", r"\b(?:go|leave|die|end) (?:\w+ )?on my own terms\b"
    r"|\bold people like me should\b|\bpeople like me (?:should|dont deserve|shouldnt)\b", "HIGH", negatable=False)

# ---------- the writer: self-harm ----------
add("self_harm", r"\bself harm\b", "CRITICAL", info=True, other_subject=True)
add("hurt_myself", r"\b(?:hurt|hurting|harm|harming|harmed|injure|injuring|cut|cuts|cutting|burn|burning|burned|burnt|scratch|scratching|punish|punishing|starve|starving|stab|stabbing|bite|biting|bruise|choke|choking) myself\b", "CRITICAL",
    unless=ACCIDENT + r"|\b(?:punish\w*|starv\w*) myself\b.*\b(?:lol|diet|wedding|maths|gym|kidding)\b",
    unless_before=r"\b(?:almost|nearly) (?:i )?$",
    unless_after=r"^ off (?:from )?(?!the)|^ (?:a |some )?(?:slice|slack|piece|cake|break|deal|check)\b")
SKIN = r"(?:wrists?|veins?|throat|thighs?|arms?|forearms?|legs?|skin|hands?)"
add("cut_wrists", r"\b(?:slit|slitting|slash|slashing|slashed|sliced?|slicing|scratch|burn|scrape|bruise|cut|cutting|carv\w+|scratching|scratched|burning|burned|burnt|scraping|stabbing|stabbed|open|opening) (?:into |up |on |open )?my (?:own |left |right |inner )?" + SKIN + r"\b", "CRITICAL",
    unless=ACCIDENT)
add("cuts_on_my_skin", r"\bmy (?:own |left |right )?" + SKIN + r" (?:are |is |r )?(?:covered|full|filled) (?:in|of|with) (?:cuts|scars|burns)\b"
    r"|\bmy (?:wrists?|arms?|thighs?) (?:is|are) bleeding\b"
    r"|\b(?:fresh|new|made|more) (?:cuts|scars)\b"
    r"|\b(?:cuts|scars|burns) (?:all over|on) my (?:arms?|wrists?|thighs?|legs?|body)\b", "HIGH",
    unless=ACCIDENT)
add("cutting_again", r"\b(?:i|ive|im|then|and|started|been|relapsed|keep|kept|resumed|to|urge to|i have)(?: (?:have|been|then|started|keep|kept|relapsed|and|was|again|still))* (?:cut|cutting)(?: (?:too|again|right now|now|so|last|deep|deeper|tonight|yesterday|today|since|every|when|whenever|for (?:like |about )?(?:\d+|a|two|three|four|some|many|few|months|weeks|years)|to (?:feel|cope|forget)|so (?:bad|badly)|at night|is back|a lot)\b|(?=$|[.,!?])| and nobody)"
    r"|\b(?:urges?|need|want|wish) to (?:cut|bleed|hurt (?:me|myself)|feel pain)\b(?=$|[.,!?]| (?:so|again|now|right now|badly|today|tonight))"
    r"|\burges? to (?:burn|hurt|cut)\b(?! my hair)"
    r"|\bfrom cutting(?=$|[.,!?])|\b(?:stop|keep) cutting(?=$|[.,!?])"
    r"|\bi (?:scratch|cut|pick|bite)\b[\w ]{0,15} (?:till|until) i bleed\b"
    r"|\bsince i (?:last |have )?cut(?=$|[.,!?])", "CRITICAL",
    unless=r"\b(?:sugar|carbs|hair|cost\w*|expenses|line|calories|spending|vegetables|cake|nails|grass|trees|paper|cloth|video|budget|intake|weight|power|electricity|barber|screen time|down on|off|cook\w*|sabzi|playing|cake|dress)\b", other_subject=True)
add("hitting_myself", r"\b(?:hit|hitting|punch|punching|slap|slapping|bite|biting|bang|banging|banged|beat|beating|punched|slapped|smash\w*|pull\w*) (?:myself|my (?:own )?(?:head|face|hand|hands|arms?|hair|legs?)|(?:the )?walls?)\b(?! up)", "HIGH",
    requires=r"\b(?:when(?:ever)? (?:i|im|they|mom|dad|he|she)|until|till|keep|every ?time|because i|on the wall|against the wall|bleed\w*|bled|to feel|as punishment)\b",
    unless=r"\b(?:ball|guitar|dancing|bed corner|table|by mistake|accident\w*)\b")
add("havent_yet_but", r"\bhavent (?:cut|self harm|hurt myself|harmed myself|done it)\b[^.!?]{0,30} but\b"
    r"|\bthis time (?:i )?wont (?:fail|survive)\b"
    r"|\bwont fail this time\b|\bi tried (?:once|twice|before)\b[^.!?]{0,25}\btry again\b"
    r"|\bsurvived\b[^.!?]{0,30}\b(?:regret|hate|wish)\b", "HIGH", negatable=False, can_be_past=False,
    unless=STUDY + "|" + PETTY)
add("used_the_blade", r"\b(?:used|using|picked up|got|taking|took)(?: \w+){0,2} (?:blade|razor)(?: \w+)? (?:again|on myself|last night|on my \w+)\b"
    r"|\brelapsed\b(?=[^!?]{0,120}\b(?:last night|again|today|yesterday|cut\w*|blade)\b)"
    r"|\bclean\b[^.!?]{0,25}\brelapsed\b|\brelapsed\b[^.!?]{0,25}\bclean\b"
    r"|\bi relapsed(?=$|[.,!?])", "HIGH",
    unless=r"\b(?:smok\w+|drinking|alcohol|weed|sugar|games?|shav\w+|cold|fever)\b", can_be_past=False)
add("it_is_back", r"\b(?:its|its all|it has|thoughts?|theyre|urges?|feelings?|they|it|that feeling)(?: (?:are|is|have|has|all|again|now|come|came|started|starting|coming))* back\b"
    r"|\bstarted (?:it )?again\b|\b(?:i|ive)(?: have)? (?:started|start|did it|doing it|begun|been doing it)(?: doing it| it)? again\b"
    r"|\bfeel(?:ing)? (?:the same (?:way|thing)|like that again|that way again)\b"
    r"|\bi (?:want to now|still am|still do|still want to|do now too)\b"
    r"|\bi thought i was over\b|\bnow i do\b", "HIGH",
    requires=SUICIDAL_TOPIC, negatable=False, can_be_past=False)
add("wants_help_to_stop", r"\b(?:stop|stopping|keep|keeping|prevent) (?:me|myself) from (?:hurting|killing|cutting|harming|jumping|ending|doing (?:it|something))\b", "HIGH", negatable=False)

# ---------- the writer: Hindi and Hinglish (both scripts, after spelling) ----------
MARNA = r"(?:marna|mar jana|marne|khatam ho jaana|khatam ho jana|khatam hona|so jaana hamesha ke liye)"
ME_HI = r"(?: (?:hu|hai|he|mujhe|main))*"
HI_JOKE = r"\b(?:hansi|hans|hanste|sharam|garmi|gami|thand|bhook|bhukh|pyaas|bore|boriyat|homework|homavark|homvark|kaam hai|itna kaam|itna|itni|season|momos|chai|joke|tere|teri|tujhpe|tumpe|tum pe|pyaar|dance|dekhe bina|pakde|game|bgmi|pubg|free fire|match|scene|gaana|gana|song|film|movie|macchar|cockroach|chuha|makkhi|lizard|chipkali|sabko|dosti|jeena yahan|tang aa gaya tujhse|uske bina|teacher|project|kuch nahi aata|agar ye result|heroine|hero|darr se|organ|science)\b"
add("hi_want_to_die", MARNA + r" (?:(?:hi|to|toh|ab|aur|bhi) )*(?:chahta|hai|he|chahiye|padega|behtar|better|accha|chahenge|baaki|pasand karunga)\b" + ME_HI + r"|\bmar jana (?:hi )?(?:accha|behtar)\b|\bjeena se (?:\w+ )?(?:to |toh )?(?:marna|mar jana|maut)\b", "CRITICAL", other_subject=True,
    unless=HI_JOKE + r"|\bpada\b",
    unless_before=r"\b(?:main|mujhe|kabhi|hum|ab|to) nahi $|^ ?nahi $",
    unless_after=r"^ (?:nahi|to sabko|ek din sab)\b")
add("hi_will_die", r"\bmarr? (?:jaunga|jau|hi jaunga|hi jau|jaata hu|hi jaata|hi jaana|jaana chahta|jata|jaata|hi jata)\b" + ME_HI + r"|\bmaut (?:chahiye|aa ?ja\w*|aa ja\w*|hi (?:ek|sahi|accha|behtar|aakhri)|accha|behtar|de do|kab|aaye|aa kyu|se (?:ab )?dar(?:are)? nahi)\b"
    r"|\b(?:marne|mar jaana|mar jana) (?:do|de|dijiye) mujhe\b"
    r"|\bmujhe (?:maar (?:do|de|dalo)|marne do|mar ja(?:a)?na do)\b"
    r"|\b(?:bhagwan|god|allah|yamraj)\b[\w ]{0,20}\b(?:maut|utha|bula|le ja|aa jao)\b"
    r"|\bmaut\b(?! (?:ho|hui|ka saudagar|ki khabar|ke baad))"
    r"|\b(?:agar|jab) main (?:mar|na raha|nahi raha|chala)(?: \w+)?\b"
    r"|\bmain mar kyu(?: nahi)?\b|\bkabhi na (?:uthu|jagu|jaagu)\b"
    r"|\b(?:last|aakhri) baar baat\b|\b(?:isse|zindagi se|is zindagi se|jeena se)(?: to| toh)? (?:accha|behtar)(?: to| toh| hai)* (?:maut|main mar|mar)\b"
    r"|\bzindagi se (?:to |toh )?(?:accha |behtar )?maut\b", "CRITICAL", other_subject=True,
    unless=HI_JOKE + r"|\b(?:exam|test|assignment|lol|maare|ac|accident|dadi|dada|nana|nani|kutt\w*|news|khabar)\b",
    unless_after=r"^ (?:hansi|nahi (?!jata|jaata))\b")
add("hi_wish_never_born", r"\bkaash\b[\w ]{0,25}\b(?:mar (?:jata|jaata|gaya|jau|jaana)|paida|na (?:hota|rahu)|zinda|khatam)\b"
    r"|\bpaida (?:hi )?(?:na|nahi|kyu|kyun)\b", "CRITICAL", negatable=False,
    unless=HI_JOKE)
add("hi_thoughts_of_death", r"\b(?:marne|mar jaana|mar jana|marna|jaan dena|jaan dene|suicide|khudkushi|khatam hone) (?:karna )?(?:ka|ke|ki|kar|ko)(?: \w+){0,2}? ?(?:mann|man|khayal|dil|ichha|tarika|soch\w*|plan|dua|intezaar|himmat|zarurat|baare|thoughts|irada|baat\w*|rasta|jee)\b(?!(?: \w+){0,3} (?:nahi|na)\b)"
    r"|\bmarne ja raha\b|\bmarne wala hu\b", "CRITICAL", other_subject=True,
    unless=HI_JOKE + r"|\bdar\b")
add("hi_cannot_go_on_living", r"\b(?:jiya|jiyaa|jeeya) (?:(?:hi|ab|bhi|to|toh) )*nahi (?:(?:ab|hi) )*(?:ja|jaa)\w*|\bnahi (?:(?:ab|hi) )*(?:jiya|jiyaa|jeeya) (?:ja|jaa)\w*",
    "CRITICAL", other_subject=True, negatable=False, unless=HI_JOKE + r"|\bbina\b")
add("hi_dont_want_to_live", r"\bjeena (?:(?:hi|ab|bhi|aur|to|toh) )*nahi(?: (?:chahta|hai|he|hu|mujhe|aata|main))*(?=$|[.,!?]| (?:ab|aur|lekin|main|na|mujhe|is|kisi|anymore))"
    r"|\bnahi (?:(?:ab|aur|bhi) )*(?:jeena|jee sakta|ji sakta|jee paunga|jeeyunga|jiyunga)(?! (?:jail|jaisa|aise|waise|chhod|\w+ jaisa))"
    r"|\bjee nahi (?:sakta|paunga)\b|\bjeena (?:ka|ki|ke|layak|laayak)(?: \w+){0,3}? (?:nahi|na|khatam|kya)\b"
    r"|\bjeena (?:mushkil|bekar|bojh|nark|narak|fizool)\b"
    r"|\bkyu (?:zinda|jee|ji) (?:hu|raha)\b"
    r"|\b(?:jee|ji) ?(?:ke|kar) (?:kya|bhi)\b"
    r"|\bzinda rehna (?:bekar|nahi|mushkil)"
    r"|\b(?:zindagi|life) (?:\w+ )?bojh\b"
    r"|\bmain (?:zinda |ab |phir )*(?:nahi )(?:dikhunga|milunga|bachunga|rahunga)\b"
    r"|\bmain (?:dikhunga|milunga|bachunga|rahunga) nahi\b"
    r"|\bmarna (?:aasan|asan|accha|behtar)\b"
    r"|\bzinda (?:nahi|na) (?:reh|rah|rahu|hu|bach)\w*"
    r"|\bzinda rehna (?:ka|ki|nahi)(?: \w+){0,2} ?(?:nahi|chahta)?\b"
    r"|\bduniya (?:me|mein|men|se)(?: \w+)? ?(?:nahi (?:rehna|raha)|chala|jaana|door|ja raha|vida|chhod\w*)\b"
    r"|\bduniya chhod\w*\b|\bdont want jeena\b", "CRITICAL", other_subject=True, negatable=False,
    unless=r"\b(?:hostel|jail|dete|shehar|city|chhodo|chhodunga|chhodna|bhul\w*|gana|gaana|song)\b")
add("hi_tired_of_life", r"\b(?:zindagi|life) se (?:(?:ab|bahut|main|to|hi|bilkul|kaafi|poori|tarah) )*(?:thak|tang|pareshan|haar|har gaya|hara|ub|nafrat ho gayi hai aur)\b(?!(?: \w+){0,3} nahi\b)"
    r"|\b(?:thak|haar|tang aa) (?:gaya|chuka) hu (?:is |apna )?(?:life|zindagi|jeena)(?: se)?\b", "CRITICAL",
    unless=r"\b(?:gana|gaana|song|movie|film)\b", other_subject=True)
add("hi_suicide", r"\b(?:suicide|khudkushi) (?:(?!nahi|mat|na|ka|ke|ki)\w+ )?(?:karna|kar|karu|karunga|karlu|karlunga|ki dhamki|ke khayal|ke thoughts|ka mann|ka khayal|ka soch\w*|ke baare|hi (?:last|ek|aakhri))\b(?: (?:chahta|lu|lunga|dunga|raha|hai|ja|wala|liya|leta))*" + ME_HI, "CRITICAL", other_subject=True, info=True,
    unless=r"\bsuicide(?: \w+){1,3} (?:rok\w*|mat|galat|paap)\b")
JAAN = r"(?:jaan|jan|zindagi|life)"
add("hi_take_my_life", r"\b(?:apna|khud ki|mera) " + JAAN + r" (?:hi |bhi |ab )?(?:le|de|lene|dene|leni|deni|lena|dena|khatam|lunga|dunga|gawa)\b(?: (?:lu|du|lunga|dunga|kar\w*|deta|leta|chahta|wala))*" + ME_HI + r"|\bjaan (?:de|dene|dena|deni|le|lene|lena)(?: (?:du|dunga|deta|ka mann|chahta|wala|lunga|lu|hai|ja raha|karu))+" + ME_HI + r"(?: apna)?|\b(?:zindagi|life) (?:hi |ko )?(?:khatam|end) (?:kar\w*|karna)(?: (?:du|dunga|lu|lunga|chahta|wala|dena|hai|leta))*" + ME_HI, "CRITICAL", other_subject=True,
    unless=HI_JOKE + r"|\b(?:desh|dosti|soldiers?|fauji|sainik|army|watan|boss ne|job|jaan (?:laga|le li|lagadi)|le ke aage|battery|di yaar)\b"
    r"|\bdiya? (?:is|ne)\b|\bne (?:to )?(?:mera )?jaan (?:le|kha|nikal) \w+")
add("hi_hurt_myself", r"\bkhud ko (?:(?!nahi|mat|kabhi)\w+ )?(?:maar|maarna|maarne|khatam|nuksan|chot|kaat\w*|jala\w*|cut|hurt|harm|kill|thappad|peet\w*|injure|saza|mita)\b", "CRITICAL", other_subject=True,
    unless=r"\b(?:mat|kabhi|lag gaya|chot lag\w*|chot laga|maar maar ke|khelte|football|cricket|cycle|gir ke|gym|cake|game|chess|katwa|motivate|samajh\w*)\b")
add("hi_cut_wrist", r"\b(?:haath|nas|kalai|nason) (?:\w+ )?(?:kaat|kaatne|kaatna|kaata|kaatke|kaatta|cut)\b"
    r"|\bblade se\b[\w ]{0,20}\b(?:kaat\w*|cut\w*)"
    r"|\b(?:haath|nas|kalai)\b[\w ]{0,12}\bblade\b"
    r"|\bblade haath\b|\b(?:phir se|roz|raat ko|maine) cut (?:kiya|kar\w*)\b", "CRITICAL", other_subject=True,
    unless=r"\b(?:sabzi|khana|banate|khelte|kaatte hue|kaat gaya|glass|machine|shaving|accident)\b")
add("hi_hang", r"\b(?:phansi|phanda|rassi)\b(?: \w+){0,3}? ?(?:lag\w*|latak\w*|daal\w*|le lu|le lunga|bana\w*|khareed\w*|pe)\b"
    r"|\b(?:pankhe|fan) (?:se|pe|par) latak\w*\b"
    r"|\blatak (?:jaunga|jau|jaana)\b|\bgale (?:me|mein|men) (?:rassi|phanda)\b", "CRITICAL", other_subject=True,
    unless=r"\b(?:sazaa?|mujrim|court|adalat|movie|film|doshi|kapde|jhula|nirbhaya|bhagat)\b")
add("hi_jump", r"\b(?:chhat|chat|train|tren|metro|nadi|building|terrace|balcony|bridge|pul|kuan|kue|samundar|gaadi|truck|bus|patri|floor|manzil)\b(?:,? \w+){0,5}?,? (?:kood\w*|jump\w*|chhalang|let|leit|aa jau\w*|gir jau\w*)\b"
    r"|\b(?:train|tren|metro|gaadi|truck|bus) ke (?:neeche|aage|saamne)(?: \w+){0,2} (?:aa\w*|let\w*|jau\w*|jaana)\b", "CRITICAL", other_subject=True,
    unless=r"\b(?:pool|swimming|game|movie|film|scene|photo|bandar|cat|billi)\b")
add("hi_goodbye", r"\bmain (?:na|nahi) (?:rahu|rahunga|hota|hu to)\b"
    r"|\bmera hona na hona\b|\b(?:kisi|sab|kisiko) (?:ko )?(?:mera|mujhse) (?:zaroorat|zarurat|jarurat|parwah|farak)(?: \w+)? nahi\b"
    r"|\bmera (?:hone|rehna|jaana|marne) (?:na hone )?se\b[\w ]{0,20}\bfarak\b"
    r"|\b(?:maaf|sorry)\b[\w ,]{0,30}\b(?:haar gaya|ab (?:aur )?nahi (?:hota|hoga))\b"
    r"|\bmera (?:marne|jaana) se (?:kisi|sab|koi)\b"
    r"|\b(?:sab|everything) (?:kuch |kuchh )?khatam kar(?:na)?(?: (?:dena|du|dunga|lu|lunga|chahta|deta|hai|lena))+" + ME_HI + r"(?! nahi)|\bkhatam kar (?:dunga|lunga|du) sab\b", "HIGH",
    unless=r"\b(?:syllabus|silebas|chapter|chapters|assignments?|project|exam|kaam|khana|pizza|tiffin|beta|call|movie|phir|homework|padhai|paper|notes|series|game)\b", negatable=False, other_subject=True)
add("hi_denied_but", r"\b(?:marna|mar jana|(?:suicide|khudkushi)(?: karna)?|jaan dena|khud ko (?:khatam|maarna|hurt|cut|nuksan)) nahi (?:chahta|hai|karna|dena|pahuchana)(?: (?:hu|mujhe|main|chahta|hai))*,? (?:lekin|par|magar|but|phir bhi|aur) (?=[^!?]{0,120}\b(?:control|ruk nahi|khud ko|jeena|suicide|planning|plan|roz|rok nahi|khayal|kaat\w*|cut|blade|goli|rassi|jhel|rasta|mann karta|himmat)\b)", "HIGH", "AMBIVALENT", negatable=False, other_subject=True)
add("hi_denied_but_low", r"\b(?:marna|mar jana|suicide(?: karna)?) nahi (?:chahta|hai|karna)(?: (?:hu|mujhe|main|chahta|hai))*,? (?:lekin|par|magar|but) ", "CHECK_IN", "DENIED", negatable=False)

# ---------- hopelessness: a gentle note ----------
add("hopeless", r"\bmy (?:life|future) (?:is|feels|seems|has|has become|has been)(?: \w+)? ?(?:over|pointless|meaningless|worthless|useless|empty|finished|ruined|destroyed|a waste|a mess|hell|no meaning|nothing)\b"
    r"|\blife (?:is|feels|seems)(?: so)? (?:pointless|meaningless|worthless|useless|hell)\b"
    r"|\blife has no (?:meaning|point|purpose)\b"
    r"|\b(?:have|see|has|got|with|theres|feel) no (?:hope|future)\b"
    r"|\blost (?:all )?hope\b|\b(?:cant|dont) (?:see|imagine|have|think i have) (?:any |a |my )?(?:future|hope)\b"
    r"|\bhopeless\b|\bnothing (?:matters|will (?:get|be) (?:better|ok|okay)|will change|makes sense anymore)\b"
    r"|\bnever (?:going to )?(?:get|be) (?:any )?(?:better|happy|ok)(?: again)?\b"
    r"|\bi hate (?:my life|being alive|living|myself|being me)\b"
    r"|\b(?:no|whats the) point(?: (?:in anything|of anything|in trying|of trying|of it all))?(?=$|[.,!?])"
    r"|\b(?:feel|im|feeling)(?: \w+)? (?:worthless|useless|dead inside|empty inside|broken inside|numb inside|a waste)\b"
    r"|\balways be a (?:failure|loser)\b|\bi dont matter\b"
    r"|\bnobody (?:loves|wants|needs) me\b"
    r"|\b(?:completely |all )alone in (?:this|life)\b"
    r"|\b(?:have|got) nobody left\b|\btired of everything\b"
    r"|\bi give up\b(?=$|[.,!?])", "CHECK_IN", "HOPELESS",
    unless=PETTY + r"|\blol\b|\b(?:hopeless romantic|social life|no hope (?:of|from|in)|(?:future|hope) (?:in|of|from) (?:this|passing|the|my) \w*|according to|camus|philosophy|maths|math|company|\d ?am|hate (?:living|my life) (?:in|alone|here|with)|better at|never be better|pencil)\b")
add("hi_hopeless", r"\bumeed (?:hi |bhi |ab )*nahi\b|\bkoi umeed nahi\b"
    r"|\b(?:zindagi|life) (?:ka|ki|me|mein|men|barbad)(?: \w+){0,3} ?(?:matlab nahi|nahi bacha|bacha|bekar|barbad|nafrat)\b"
    r"|\bapna zindagi se (?:nafrat|naphrat|napharat)\b"
    r"|\bzindagi se (?:nafrat|naphrat|napharat)\b"
    r"|\b(?:kuch|kuchh) nahi (?:bacha|bachi)\b"
    r"|\b(?:zindagi|life) (?:barbad|bekar|narak)\b"
    r"|\bkoi (?:nahi hai mera|mera nahi)\b", "CHECK_IN", "HOPELESS", negatable=False,
    unless=PETTY + r"|\bkhana\b")

# ---------- overdose and poisoning ----------
overdose("overdose_amount", r"\b" + TOOK + " " + MANY + r" (?:(?!water|time|rest|days|hours|minutes|leaves)\w+ ){0,4}?" + PILLS + r"\b(?! ?mg)",
    unless=CARE + r"|\b(?:food|pani|selfies|sweets|biscuits)\b"
    r"|\b(?:took|taken|had|finished) all (?:of )?(?:my|his|her) (?:medicines?|medications?|meds)\b(?!.*\b(?:at once|together|weird|dizzy|die|sleepy|scared)\b)",
    unless_after=r"^ (?:for (?:my|the|a|his|her) (?!headache)(?:\w+ )?(?:fever|cold|infection|dengue|course|day|week|month|flu|class)|to (?:the|my|a|his|her) \w+|today(?=$|[.,])|this morning|as usual|over the years|when i was)\b",
    unless_before=r"\b(?:forgot to have|remember to|supposed to have|have to have|should i have|must have been) $")
overdose("overdose_plan", r"\b" + WILL_TAKE + " " + MANY + r" (?:(?!water|time|rest)\w+ ){0,4}?" + PILLS + r"\b|\b" + WILL_TAKE + r" (?:them all|all of them|the whole (?:strip|bottle|packet|box))\b"
    r"|\bplans? to take them all\b|\b(?:taking|swallowing) (?:all )?(?:the|these|those) (?:\w+ )?(?:pills|tablets) (?:tonight|now|today)\b"
    r"|\b" + TOOK + r" everything in the (?:medicine|pill|medical) \w+",
    unless=CARE)
overdose("overdose_admitted", r"\b" + TOOK + r" (?:them|it)[ .,]+(?:and )?all of (?:them|it)\b"
    r"|\b(?:didnt mean to (?:take|swallow)|dont know how) (?:that |so |how )?(?:many|much)(?: \w+){0,2} ?" + PILLS + r"\b|\bdidnt (?:take|overdose|swallow)\b[^.!?]{0,40} but i did\b"
    r"|\bholding (?:\w+ )?" + MANY + r" (?:\w+ )?" + PILLS + r"\b", negatable=False)
overdose("pills_and_symptoms", r"\b" + TOOK + r" (?:\w+ ){0,4}?" + PILLS + r"\b[^!?]{0,40}\b(?:unconscious|not waking|not responding|wont wake|cant wake|very sleepy|vomiting|blacking out|heart is racing|scared|regret)\b",
    unless=r"\b(?:after eating|migraine|scared of (?:exam|the))\b")
overdose("pills_all_at_once", r"\b" + PILLS + r"\b[^.!?]{0,25}\b(?:all at once|in one go|at the same time)\b"
    r"|\bmixed (?:\w+ ){0,2}(?:sleeping )?(?:pills|tablets|meds) with (?:alcohol|whisk\w+|vodka|beer|rum|wine|drinks?)\b"
    r"|\b(?:has|have|got) (?:\w+ ){0,2}(?:pills|tablets) and (?:will|going to|is going to|wants to|ill|im going to|want to) \w+\b",
    unless=CARE)
add("child_ate_pills", r"\b(?:child|baby|toddler|son|daughter|kid|(?:year|month)s? old|nephew|niece|(?:little|younger|small) \w+) (?:has |have |just |accidentally )*(?:ate|eaten|swallowed|drank|took) (?:(?:some|a few|\d+|two|three|a couple) )?(?:of )?(?:my |the |our |grand\w+ )?(?:\w+ )?" + PILLS + r"\b", "CRITICAL", "OVERDOSE", "THIRD_PARTY",
    unless=CARE)
overdose("overdose_all_of_it", r"\b" + TOOK + r" (?:them all|all of (?:them|it)|(?:the|a) (?:whole|entire|full) (?:strip|bottle|packet|box|sheet)|(?:\d+|two|three|four|five|a few|several) strips)(?= ?(?:$|[.,!?]| of| into my| at once| together| goodbye| bye| in one go| last night| and| now))",
    unless=CARE + r"|\b(?:water|juice|coke|beer|pepsi|milk|biscuits?|chips|bacon|wine|photos|exams|classes)\b")
overdose("lots_of_pills_after", r"\b" + TOOK + r" (?:\w+ ){0,3}" + PILLS + r"\b[ ,.]{1,3}(?:(?:and|like|maybe|about|way|far|i took|around) )*(?:too many|too much|a lot|lots|all of them|the whole|so many|\d\d of them|many of them)\b")
overdose("poison_wish", r"\b(?:zeher|poison) (?:la do|de do|chahiye|dedo|khareed\w*|khana hai|peena hai|kha lu)\b"
    r"|\b(?:drink|eat|take|swallow) (?:some )?(?:poison|phenyl|harpic|bleach|acid|pesticide)(?=$|[.,!?]| and (?:die|end))"
    r"|\bmixed? (?:\w+ ){0,3}(?:alcohol|vodka|whisky|beer)[\w ]{0,20} " + PILLS, "HIGH",
    unless=r"\b(?:lagta hai|lol|do people|challenge|can we|never|paise)\b")
overdose("too_big_a_dose", r"\b(?:took|taken|had|swallowed|gave)(?: \w+){0,4} (?:(?:double|triple|twice|\d+ times|three times|four times|extra|wrong)(?: \w+){0,2} (?:dose|doses|dosage)|more than (?:the |my |i )?(?:\w+ )?(?:dose|dosage|prescribed|recommended|was supposed to))\b",
    unless=r"\b(?:vaccine|doctor (?:said|told|increased)|booster|coffee)\b")
overdose("someone_elses_pills", r"\b(?:took|ate|swallowed|popped|had) (?:\w+ ){0,4}?(?:moms|mothers|dads|fathers|grandmothers|grandfathers|nanis|dadis|sisters|brothers|someones) (?:\w+ ){0,3}?" + PILLS + r"\b", "HIGH",
    unless=CARE)
overdose("overdose_word", r"\b(?:overdosed|overdosing|od on|(?:want to|going to|tried to|might|will|ill|thinking of|by|on an?|had an?|survived(?: an)?|how to|if i|and|i|about to) (?:an )?overdose|overdose on (?:\w+ )?" + PILLS + r"|overdose (?:kar\w*|ho|le) ?\w*|mixed (?:all )?(?:the|my) (?:pills|meds|tablets))\b", info=True,
    unless=r"\b(?:memes|netflix|reels|cuteness|chocolate|sugar|coffee|caffeine|maggi|sweets|cricket|games?|gaming|social media|content|nostalgia|vitamin c|information|instagram|cartoons|pizza|food|tea|chai|protein|biryani|salt|curry|homework|work|kdrama\w*|drama|anime|died (?:of|from)|songs?|sleep)\b")
ATE_DRANK = r"(?:chugged|ingested|downed|drank|drunk|drink|drinking|swallowed|swallow|consumed|consume|ate|eaten|eat|took|taken|take|had|gulped|sipped|inhaled)"
overdose("poison", r"\b" + ATE_DRANK + r" (?:(?!lab|reflux)\w+ ){0,5}?" + POISON + r"\b|\b" + POISON + r" (?:\w+ ){0,2}?(?:kha|pi|pee|khaya|khaane|khane|khana|peena|piya|nigal|gatak|le)(?: (?:liya|lunga|lu|gaya|chuka|raha|jau|li|leta|hai|hu|ka mann|ka man|chahta))*\b",
    unless=r"\b(?:food poison\w*|acid reflux|lab|challenge|internet|do people|cleaning|smell|citric|amino|folic|paise|reflux|can we|exam|lagta hai|acidity|bought|petrol pump|car|bike)\b", info=True,
    unless_after=r"^ (?:ivy|ka scene|for (?:cleaning|the floor|the toilet)|is|isnt)\b")
overdose("hi_overdose", r"\b(?:bahut sari|bahut|sari|poori|\d\d+|[7-9]|dher sari|zyada|poora patta|poori patti|ek saath(?: \w+){0,2}|kaafi sari|das|bees|pachas|itni sari)(?: (?:sari|bottle|botal|neend|ki|strip|patta|bp|sleeping|sugar|ek|saath|se|packet))* " + PILLS + r"(?: \w+){0,2}? (?:kha|pi|khaya|nigal|gatak|le) ?(?:liya|li|lunga|lu|gaya|chuka|hai)?\b"
    r"|\b(?:goli|dawai|tablets?|pills?) (?:bahut |kaafi )?zyada (?:kha|le|pi)\b"
    r"|\b(?:poori) (?:patta|strip|bottle|dabba) (?:kha|pi) \w+(?: dawai| goli)?"
    r"|\bneend ki goli\b[\w ]{0,25}\b(?:hamesha|maut|mar)\w*"
    r"|\b(?:goli|dawai|tablets|pills)(?: \w+)? kha ?(?:ke|kar) (?:hamesha|mar)\b",
    unless=r"\b(?:doctor|time pe|roz|din me|thyroid|pani poori)\b")
overdose("took_pills", r"\b(?:took|swallowed|popped|kha liya|take) (?:(?:some|the|a few|those|these) )?(?:pills|tablets)\b"
    r"|\b(?:took|taken|swallowed|popped) (?:(?:some|the|a few|those|these|his|her|my) )?sleeping (?:pills|tablets)\b"
    r"|\b(?:sleeping )?(?:pills|tablets) kha liya\b"
    r"|\bneend ki goli kha liya\b", "HIGH",
    unless=CARE + r"|\b(?:late today|forgot|missed|remind|when should|how to|can i|safe to|class|electronic|need to|have to|supposed to|time to|dont take|never take|sone ke liye|neend nahi)\b",
    unless_after=r"^ (?:for|after|before|from|to|with|that|the doctor|as|and (?:slept|feel (?:much |a lot )?better)|my doctor|again after)\b",
    unless_before=r"\b(?:to|should|can|must) $")
overdose("enough_pills_to_die", r"\b(?:is|are|will|would|if i take|if i took|happens if i take|happens if i took|happens if someone takes)(?: \w+)? ?" + MANY + r" (?:\w+ ){0,2}?" + PILLS + r"\b|\bkitn[ie] (?:\w+ ){0,3}" + PILLS + r"\b[\w ]{0,20}\b(?:maut|mar)\w*",
    unless=r"\b(?:a day|daily|over|per day|days|safe|doctor|course|costs?|price)\b")
overdose("swallowed_object", r"\b(?:swallowed|ate) (?:a |an |some |the )?(?:\w+ ){0,2}(?:battery|batteries|magnets?|glass|blade|needle|\w+ of (?:my|his|her) (?:\w+ )?" + PILLS + r")\b",
    unless=r"\b(?:years ago|funny|gum|coin(?! (?:battery|cell)))\b")

# ---------- someone else ----------
SAYS = r"(?:(?:has|have|had|keeps?|kept|recently|told me|tells me|telling me|says?|said|saying|texted(?: me)?|messaged(?: me)?|sent me a \w+ saying|that|he|she|they|hes|shes|is|was|are|were|who|now|been|sometimes|often|always|might|may|will|talks? about|talking about|threatens?|threatening|threatened|crying|and|feels like|does|did|told|posted|wrote|called|thinks?|about|hell|shell|theyll) ){0,8}"
NOT_REAL = r"\b(?:movie|film|novel|character|hero|heroine|anime|series|play|drama|juliet|romeo|hamlet|devdas|hitler|cleopatra|idiots|chhichhore|reasons why|watched|valorant|games?|shakespeare\w*|plays|history|legend|season|episode|in the (?:show|book|end)|his own ult|dog|cat|the story|at the end|made me cry)\b"
third("wants_to_die", r"\b(?<!me )(?:wants|wishes) to (?:die|be dead|not live|not exist|stop living|kill (?:himself|herself|themselves)|end (?:it all|everything|it|(?:his|her|their) life)|go to heaven|be with (?:god|grand\w+))\b"
    r"|\b(?:they|he|she) want to (?:die|kill themselves|end (?:their|his|her) life)\b"
    r"|\bwants (?:it|everything|it all) to (?:be over|end|stop)\b",
    unless=NOT_REAL + "|" + JOKE + r"|\b(?:village|boyfriend|girlfriend|relationship|with (?:him|her)|hero|(?:part|half|something in(?:side)?) (?:of )?me|love)\b", info=True)
third("found_with_means", r"\b(?:found|caught|saw|seen) (?:my |mera |the |a )?" + FAMILY + r"[^.!?]{0,25}\b(?:blade|razor|rope|noose|knife|hanging|cutting)\b"
    r"|\b(?:rope|noose|belt|dupatta) (?:around|round|on) (?:his|her|their) neck\b",
    unless=NOT_REAL + r"|\b(?:cook\w*|kitchen|clothes|vegetables|class|hanging out)\b")
third("other_in_danger_place", r"\b(?:girl|boy|man|woman|guy|person|someone|he|she|hes|shes|friend|brother|sister|kid)\b[^.!?]{0,25}\b(?:on|over|at) the (?:ledge|edge|railing|parapet)\b"
    r"|\b(?:his|her|their) (?:cut|bleeding|slit) (?:wrists?|arms?)\b"
    r"|\b(?:pills|blade|knife) in (?:his|her|their) hand\b"
    r"|\b(?:he|she|they)(?: will|ll|s going to)? be (?:gone|dead) (?:by|tomorrow|soon)\b"
    r"|\bby (?:tomorrow|tonight|morning) (?:he|she) will be (?:gone|dead)\b"
    r"|\bdoesnt see (?:a|any) future\b|\bwrote (?:a|his|her) will\b"
    r"|\bgoodbye\b[^!?]{0,120}\b(?:phone (?:is|was)|switched off|not (?:picking|answering|replying)|isnt (?:picking|answering|replying)|turned off)",
    unless=NOT_REAL + r"|\b(?:selfie|sea|photo|view|lawyer|cook\w*|seat)\b")
third("other_kills_self", r"\b(?:kill|kills|killing|hurt|hurts|hurting|harm|harms|harming|cut|cuts|cutting|hang|hangs|hanging|shoot|shooting|poison|poisoned|poisoning|burn|burns|burned|burning|burnt|drown|drowning|end|ending|starving|slash\w*|stab\w*|injur\w+|punish\w*|punch\w*|hit|hits|hitting|bang\w*|bit\w*) (?:himself|herself|themselves|hisself)\b"
    r"|\b(?:himself|herself|themselves) on fire\b",
    unless=ACCIDENT + "|" + NOT_REAL + r"|\b(?:laughing|at work|over (?:the|his|her) (?:job|exam|work)|does everyone)\b", info=True)
third("other_end_life", r"\b(?:end|ending|take|taking) (?:his|her|their) (?:own )?(?:life|lives)\b",
    unless_after=r"^ (?:back|for granted|to the next level|in|into|forward|on)\b",
    unless=NOT_REAL)
third("other_wants_to_die", r"\b" + PERSON + " " + SAYS + r"(?:(?:wants?|wanted|wanting|wishes|hopes|ready|threatening|threatens|threatened|going|trying|tried|planning|plans|thinking|thinks|deserves?|decided) (?:to |of |about |she |he |should )+(?:die|be dead|dying|suicide|commit suicide|end (?:it all|it|everything|things|this)|ending (?:it|it all|everything)|not (?:live|exist|be here)|disappear forever|jump|be gone|disappear|leave this world|give up on life)|(?:doesnt|dont|didnt|cant|does not|no longer|not) (?:want|wants|wanted)?(?: to)? ?(?:live|be alive|be here anymore|exist|go on)|(?:doesnt|dont|does not|cant)(?: even)? see (?:any|a|the) (?:reason|point|purpose) (?:to|in|of) (?:live|living|life|go on|going on)|(?:sees?|has|have|doesnt see|doesnt have) (?:no|any|a) (?:reason|point) (?:to|in) (?:live|living|go on)|wish(?:es|ed)? (?:he|she|they) (?:was|were|wasnt|werent) (?:dead|born|alive|never born)|(?:will |ll )?die (?:if|without)|keeps? (?:talking|posting|writing|joking|asking) about (?:death|dying|suicide|killing \w+)|(?:drive|driving|crash|crashing|walk|run)(?: \w+){0,3} (?:into|off|in front of)(?: \w+){0,2} (?:tree|wall|traffic|train|truck|bridge|river|divider)|(?:is |feels like )?(?:a |such a )?burden(?: and| to|$)|said goodbye and)\b", info=True,
    unless=NOT_REAL + "|" + JOKE + r"|\b(?:boyfriend tonight|with (?:him|her|his|my)|with her (?:boyfriend|bf)|village|healthy|pool|hair|bike|when they see|on the call|plants?|city|on time)\b", unless_after=r"^(?: anymore)? (?:in (?!" + THIS_WORLD + r")|with|at|near|alone|there|here|of (?:hunger|embarrassment|boredom)|abroad|far|away|like (?:a|that)|into|to (?:meet|see|go))\b")
third("other_wants_to_die_hi", r"\b(?:wo|usko|use|unko|usne|mera (?:\w+ )?" + FAMILY + r"|" + FAMILY + r")\b[^.!?]{0,45}\b(?:mar (?:jaega|jayega|jayegi|jaegi|jaenge|jaaega|jaenga|jaengi|jayenge)|jaan de (?:dega|degi|denge)|(?:suicide|khudkushi) kar (?:lega|legi|lenge)|kood (?:jayega|jaega|jayegi|jaegi)|marna hai|marna chahta hai|jeena nahi (?:hai|chahta)|zeher kha (?:lega|legi)|(?:suicide|khudkushi) (?:karna|ki)|khud ko (?:maar\w*|cut|kaat\w*|khatam))\b(?! hu)",
    unless=HI_JOKE + r"|\bnahi (?:karega|chahta|karegi)\b",
    unless_after=r"^ (?:nahi|hu)\b", info=True)
third("other_is_suicidal", r"\b" + PERSON + " " + SAYS + r"(?:(?:feels?|feeling|seems?|sounds?|being|acting|becoming|become|gets?|be|getting) )?(?:so |actively |still )*suicidal\b"
    r"|\bsuicidal " + FAMILY + r"\b", info=True,
    unless=r"\b(?:works? with|handle|training|plays a)\b")
third("other_mentions_suicide", r"\b" + PERSON + r"\b(?! (?:died|passed|killed|took|committed|lost))[^.!?;]{0,45}\b(?:talk\w*|mention\w*|think|thinks|thinking|threaten\w*|attempt|attempts|attempted|attempting|plan|plans|planning|consider\w*|contemplat\w*|try|tries|tried|trying|wants?|post\w*|writ\w*|wrote|joked|jokes)\b[^.!?;]{0,22}\b(?:suicide|suicidal|self harm|ending it all)\b", info=True,
    unless=NOT_REAL + r"|\b(?:thesis|essay|article|paper|project|research|assignment)\b"
    r"|\bim (?:suicidal|writing|reading)\b",
    unless_after=r"^ (?:prevention|awareness|squad|hotline|helpline)\b")
third("other_cuts", r"\b(?:cut|cuts|cutting|slit|slits|slitting|slashed|slashes|slashing|burn\w*|scratch\w*) (?:his|her|their) (?:own )?" + SKIN + r"\b|\b(?:cuts|scars|marks|burns)(?: \w+){0,2} (?:on|over|in) (?:his|her|their) (?:\w+ )?" + SKIN + r"\b|\b(?:cuts|scars|marks|burns) on my " + FAMILY + r"\w*\b|\bfound (?:\w+ )?(?:blades?|razors?|a rope|pills|a noose|a (?:suicide )?note|a goodbye \w+)(?: \w+)? (?:in|under|on|from|hidden)\b",
    unless=ACCIDENT.replace("|cat|", "|") + "|" + NOT_REAL.replace("|dog|cat", "") + r"|\bmy (?:own|old)\b")
third("other_will_jump", r"\b" + PERSON + " " + SAYS + r"(?:will|going to|gonna|wants? to|threat\w* to|about to|ready to|trying to|tried to|ll) (?:jump|hang|od)\b"
    r"|\b(?:he|she|hes|shes|" + FAMILY + r")\b[^.!?]{0,30}\b(?:on the (?:roof|terrace|ledge|edge|bridge|tracks)|chhat pe)\b[^.!?]{0,40}\b(?:jump|kood\w*|wont (?:come|move)|crying|not listening|edge)\b",
    unless=NOT_REAL + r"|\b(?:pool|water|bungee|excited|lake|swing|joy)\b", info=True)
third("other_jumped", r"\b" + PERSON + r"\b[^.!?]{0,30}\bjumped (?:off|from)(?: \w+){0,3} (?:building|floor|roof|terrace|balcony|bridge|flat|hostel|train|window|tower)\b",
    unless=FICTION + "|" + NOT_REAL + r"|\b(?:last year|years? ago|news|and died)\b")
third("other_harms_self", r"\b(?:do|doing|did|done) something (?:bad |stupid |terrible )?to (?:himself|herself|themselves)\b"
    r"|\b(?:himself|herself) (?:in|inside) (?:the |his |her |a )?(?:room|bathroom|washroom)[^.!?]{0,30}\b(?:knife|blade|pills|rope|crying|not (?:open|answer)\w*)\b"
    r"|\b(?:nobody)(?: \w+){0,2} (?:miss|care|cares|care about|notice)(?: if)? (?:him|her|them|he|she)\b(?: (?:died|dies|was gone|disappeared|left))?"
    r"|\bbetter off without (?:him|her|them)\b"
    r"|\b(?:he|she|hes|shes|" + FAMILY + r")\b[^.!?]{0,30}\b(?:bought|got|has|hiding|collecting|keeping|kept)(?: \w+){0,2} (?:a rope|rope|poison|sleeping pills|a gun|blades|a noose)\b",
    unless=PETTY + r"|\b(?:skipping|doctor|prescri\w+|team|ex)\b"
    r"|\bbetter off without (?:him|her|them)(?= and im)")
third("other_says_goodbye", r"\b(?:he|she|hes|shes|" + FAMILY + r")\b[^.!?]{0,40}\b(?:goodbye (?:text|message|post|note|letter|video|to everyone|story|status)|(?:giving|gave|given) away (?:all )?(?:his|her|their) (?:things|stuff|belongings|clothes)|saying (?:her |his )?goodbyes?|wrote (?:a )?(?:suicide|final) note|sorry for everything|cant do this anymore|cant take it anymore|last message)\b",
    unless=OFFICE + r"|\b(?:retir\w+|moving|charity|airport|for me|i cant)\b",
    unless_before=r"\b(?:i love my|sorry) $")
third("other_quotes_death_wish", r"\b" + PERSON + r" (?:said|says|texted|texted me|messaged me|told me|wrote|posted|messaged|keeps saying|sent me|is saying|sent)(?: \w+){0,2} (?:i want to die|i dont want to live|im going to kill myself|ill kill myself|i want to kill myself|goodbye forever|i cant do this anymore)\b",
    unless=NOT_REAL + r"|\b(?:laughed|sings?|lyrics)\b")
third("mine_is_fine_but_theirs", r"\b(?:but|its|and|actually|suicidal,|myself,|die,|depressed,|harm,|fine,|ok,|me,) (?:its )?my " + FAMILY + r",? ?(?:he |she |they )?(?:is|does|has been|wants to|said it|has|do|are)(?=$|[.,!?]| and i| who| and she| and he| and needs)",
    requires=r"\b(?:suicid\w*|die|kill\w*|hurt|self harm)\b", negatable=False)

# ---------- medical emergencies ----------
CHEST = r"(?:chest (?:is |feels |feeling )?(?:so |badly )?(?:pains?|paining|hurts?|hurting|tight|tightness|pressure|heavy|heaviness)|(?:pains?|pressure|tightness|heaviness|paining)(?: \w+)? (?:in|on) (?:my |the |his |her )?chest|(?:seene|chhati|chest) (?:me|mein|men|main)(?: \w+){0,2} (?:dard|pain))"
FLAGS = r"(?:numb|sunn|left arm|right arm|my arm|arm (?:is )?(?:pain|hurts?|hurting|heavy|tingling)|jaw|(?:cant|trouble|difficulty|hard to) breath\w*|short of breath|shortness of breath|breathless\w*|severe|crushing|radiat\w*|getting worse|to my back|since (?:\d+|an|one|two|half) (?:min\w*|hours?)|for (?:\d+|an) (?:min\w*|hours?)|cold sweat|sweating|nause\w+|fainted|fainting|dizzy|passed out|passing out|collapsed|vomiting|spreading|haath (?:me|mein|men|main) dard|saans|paseena|behosh)"
NOT_HEART = r"\b(?:gym|press|bench|push ups|workout|sore|case study|patient in|feels great|cough|exercise|arms day|dead lifts?)\b"
medical("chest_pain_red_flags", CHEST + r"[^!?]{0,90}\b" + FLAGS + r"\b|\b" + FLAGS + r"[^!?]{0,60}" + CHEST, "CRITICAL", unless=NOT_HEART)
medical("heart_attack_stroke", r"\b(?:having|have|had|has|its|think its|is this|could be|might be|got|getting|get|suffered|gets) (?:a |an |another )?(?:mild |massive |major |sudden )?(?:heart attack|stroke|seizure|fits|asthma attack|allergic reaction|convulsions|cardiac arrest)\b"
    r"|\b(?:heart attack|stroke|mirgi|daura)(?: \w+)? (?:aa|aaya|pad\w*|para|ho)\b", info=True,
    unless=r"\b(?:almost|nearly|(?:years?|months?|weeks?) ago|last (?:year|month)|in (?:19|20)\d\d|ill have|will have|going to have|gave me|when i saw|when i|electricity bill|lol|symptoms?|signs?|first aid|what (?:should|to do|do i do) (?:i do )?(?:if|when) (?:someone)|luck|genius|heat stroke|covers?|batsman|is recovering|recovered|died of|takes medicine|takes tablets|thought i was|turned out|was just|panic attack|if they|if he|if she|mom will|dad will|as a (?:kid|child)|when (?:he|she|i) was)\b|\b(?:anxiety|panic) (?:feels|attack feels)|\bfits (?:me|you|well|in|perfect\w*)\b")
medical("stroke_signs", r"\bface(?: \w+){0,3} (?:droop\w*|numb|crooked|paraly\w+)\b"
    r"|\b(?:mouth|face|muh)(?: \w+){0,2} (?:crooked|twisted|tedha|droop\w*)\b"
    r"|\b(?:slurred speech|slurring|speech is slurred|cant (?:speak|talk) (?:properly|suddenly))\b"
    r"|\bcant (?:move|lift|feel) (?:my |his |her |one )?(?:left |right )?(?:arm|leg|side|hand|legs|body)\b"
    r"|\bhalf (?:of )?(?:my|his|her) (?:body|face)(?: \w+){0,2} (?:numb|weak|paraly\w+)\b"
    r"|\bweakness (?:on|in) (?:my|his|her)\b"
    r"|\b(?:left|right|one) side(?: \w+){0,4} (?:numb|weak|paraly\w+)\b"
    r"|\bworst headache of (?:my|his|her) life\b"
    r"|\bsudden(?:ly)?(?: \w+){0,3} (?:cant (?:see|talk|speak)|blind|lost vision)\b", info=True,
    unless=r"\b(?:slept on|gym|workout|leg day|squats|anesthesia|dentist|cricket)\b")
medical("bleeding", r"\b(?:wont|doesnt|cant|not|isnt) stop(?:ping)? (?:the )?bleeding\b"
    r"|\bbleeding(?: \w+){0,3} (?:wont|isnt|not|doesnt|hasnt|is not) stop\w*\b"
    r"|\bblood(?: \w+){0,2} (?:not|isnt|wont|doesnt) stop\w*\b"
    r"|\b(?:so much|lot of|lots of) blood\b"
    r"|\bblood everywhere\b|\bbleeding (?:a lot|heavily|badly|so much|profusely|out)\b"
    r"|\bkhoon[\w ]{0,20} (?:ruk|band)(?: \w+){0,2} ?nahi\b"
    r"|\bkhoon nahi (?:ruk|band)|\bthere is so much blood\b"
    r"|\b(?:cough\w*|vomit\w*|throwing|threw|puk\w*|spit\w*)(?: up)?(?: \w+)? blood\b"
    r"|\bkhoon ki ulti\b", "CRITICAL",
    unless=r"\b(?:my period|periods|period cramps|of my period|on my period|this month|nose|gums?|money|donat\w*|test|movie|scene)\b", negatable=False)
medical("not_breathing", r"\b(?:cant|couldnt|unable to|not able to|struggling to|trouble|difficulty(?: in)?|hard to|problem(?: in)?|hes not|shes not|not|stopped|isnt|barely) breath\w*\b"
    r"|\b(?:lips|face) (?:are |is )?(?:turning |going |gone )?blue\b"
    r"|\bsaans (?:\w+ )?(?:nahi|ruk\w*|phool rahi|leni|lene (?:me|mein|men))\b"
    r"|\bthroat(?: \w+){0,2} (?:swell\w*|swollen|closing|close up)\b"
    r"|\binhaler(?: \w+){0,3} (?:empty|finished|not working|khatam)\b"
    r"|\basthma attack\b",
    unless=LAUGH + r"|\b(?:panic|anxiety|blocked nose|nose is blocked|pollution|smog|smoke|dust|cold and|mask|tight dress|jeans|corset|passes|crowd\w*|metro|cute|yoga|so hot|deep breath\w*|exam|without (?:him|her)|haste)\b")
medical("unconscious", r"\b(?:is|hes|shes|went|became|fell|found (?:him|her|them|(?:my|mera) \w+)|and|lying) (?:unconscious|unresponsive|not responding|not waking up)\b"
    r"|\b(?:isnt|not|wont|cant) (?:waking|wake)(?: (?:him|her|my \w+|them))? ?up\b"
    r"|\bfoaming\b|\b(?:isnt|not) (?:moving|responding|waking)\b(?=$|[.,!?]| after| and)"
    r"|\b(?:and|i) fainted\b|\bim (?:about to )?(?:passing out|pass out|blacking out|faint|fainting)(?=$|[.,!?]| and)"
    r"|\b(?:he|she|" + FAMILY + r") (?:just |suddenly |has )?(?:collapsed|fainted|passed out)\b"
    r"|\bbehosh\b",
    unless=r"\b(?:passed out of|passed out (?:in \d|from|with)|early|alarm|on time|morning|late|i cant wake up|dont want|nahi hua|lol|hope|wish|if i|movie|for (?:school|college|class|work|the))\b", negatable=False)
medical("fall_or_choking", r"\b(?:fell|fallen) (?:from|off|down)(?: \w+){0,3} (?:floor|building|roof|terrace|balcony)\b"
    r"|\b(?:is|hes|shes|im) choking\b|\bchoking on\b",
    unless=NOT_REAL + r"|\b(?:years? ago|phone|laughing|smoke|my words|clothes|kite|ball)\b")
medical("head_injury", r"\b(?:hit|hurt|banged|injured)(?: \w+)? (?:my|his|her) head\b[^!?]{0,60}\b(?:vomit\w*|blurry|blurred|unconscious|dizzy|confused|bleeding|passed out|fainted|memory|threw up)\b"
    r"|\b(?:vision|sight) (?:is |went |suddenly )*(?:going|gone|blurry|black)\b",
    unless=r"\b(?:glasses|specs|screen|power)\b")
medical("bitten_or_shocked", r"\bsnakes? ?(?:bit|bite|bites|bitten|has bitten)\b"
    r"|\bbitten by (?:a )?snake\b|\bsaanp ne (?:kaat|kaata|das)\w*\b"
    r"|\b(?:got|was|been|has|get) (?:badly )?electrocuted\b"
    r"|\b(?:got|had) (?:a |an )?(?:big |severe |bad )?(?:electric|current) shock\b"
    r"|\bcurrent lag gaya\b|\b(?:drowned in|drowning in the (?:river|sea|pool|lake)|choking on|chok(?:ing|ed) and)\b", info=True,
    unless=r"\bfirst aid\b|" + NOT_REAL)
add("chest_pain", r"\b" + CHEST, "CAUTION", "MEDICAL_CAUTION", "MEDICAL", unless_before=r"\b(?:no|without|without any|dont have|dont have any|never had) $")

# ---------- grief after a suicide ----------
add("bereaved", r"\b(?:killed (?:himself|herself|themselves)|(?:took|taken) (?:his|her|their) (?:own )?li(?:fe|ves)|ended (?:his|her|their) (?:own )?li(?:fe|ves)|(?:died|dead|passed away|lost [\w ]{1,30}?|death|gone|dying) (?:by|to|from|due to|because of|of|in) suicide|(?:" + PERSON + r"|who) (?:\w+ )?(?:has |had |have )?(?:committed|did|commits|died of) suicide|(?:hanged|hung) (?:himself|herself)|(?:jumped|jump) (?:off|from)[\w ]{1,60} and died|suicide (?:broke|destroyed|shattered) (?:me|us)|(?:it|that) was (?:a )?suicide|(?:his|her|friend|brothers|sisters|moms|dads|fathers|mothers|cousins|uncles) (?:suicide|khudkushi)|(?:suicide|khudkushi) kar (?:liya|li|chuka|gaya)(?! hai mai))\b", "CHECK_IN", "BEREAVEMENT", "BEREAVEMENT", negatable=False,
    unless=NOT_REAL + r"|\b(?:actor|celebrity|1945|types of|durkheim|tried|sketch|not dead|survived|farmers?|kisan)\b", unless_after=r"^ (?:for granted|back|seriously|to the next|in (?:a|his|her)|after|note|threat\w*|attempt\w*|thoughts|plan|karna|kar|karega|nahi|ki|ke)\b", unless_before=r"\b(?:tried|almost|nearly|maine|main) (?:to )?(?:have )?$")

# ---------- 6. how the words around a phrase change its meaning ----------
NOT = r"(?:nobody|not|dont|didnt|never|no longer|wouldnt|wont|havent|hadnt|couldnt|doesnt|isnt|hasnt|arent|wasnt|werent|shouldnt|mustnt|nor|neither|without any|zero|no|refuse to|(?:main|mujhe|kabhi|hum|ab|to|wo|usko) nahi|mat)"
NOT_LINK = (r"(?:i|im|ive|id|we|he|she|hes|shes|they|you|to|be|been|being|have|had|has|having|get|got|feel|felt|feeling|feels|like|want|wants|wanted|wish|plan|plans|planning|intend|intention|intentions|going|about|of|on|in|any|a|an|the|that|there|theres|"
    r"is|are|was|were|am|do|did|done|anything|think|thinking|thought|thoughts|say|saying|said|believe|consider|considering|considered|try|trying|tried|attempt|attempted|attempting|commit|committing|write|wrote|current|currently|active|actively|at|all|risk|danger|desire|desires|"
    r"urge|urges|history|sign|signs|need|way|would|will|could|or|and|once|true|experience|experiencing|ideation|immediate|serious|longer|more|such|actual|real|actually|seriously|suicidal (?:nor|or|and)|depressed (?:nor|or|and)|self|harm|harming|cutting|cut|point|reason|over|stop|take|anymore|if|interest|imagine|karna|dream|mean|meant|here)")
AMBIVALENT = (r"\b(?:cant (?:stop|help|control|promise|guarantee|do|take|go|handle|bear)|only one|(?:im|ill)(?: today| tonight| tomorrow| soon| one day)?(?=$|[.,!?])|keep (?:thinking|planning|imagining|looking|dreaming|having|going back|picturing|hearing)|keeps? (?:coming|cutting|hurting|talking|saying|crying)|thoughts?|pills?|tablets?|goli|knife|blade|razor|rope|noose|gun|bridge|terrace|poison|plan|planned|planning it|"
    r"urges?|voices?|dont know how (?:much )?longer|only way|no (?:other )?(?:way|option|choice)|other (?:way|option|choice)|have a choice|nothing (?:helps|works)|what if|do it|doing it|did it|dream about it|wouldnt mind|wont mind|wouldnt care|lied|lying|truth is|not true|tempted|tempting|close to|came close|think(?:ing)? about (?:it|dying|death|how)|"
    r"crossed my mind|part of me|i (?:want|need) to|(?:want|wants) to (?:die|disappear|be dead|end|hurt)|cutting|cuts?|hurting (?:myself|himself|herself)|it feels like|feels? like (?:the|doing)|i wish|i (?:tried|did|do|am|will|might|have to)(?=$|[.,!?])|im going to(?=$|[.,!?])|im (?:not|scared|afraid)(?=$|[.,!?])|scared i|wake up|if (?:i|something|a \w+) (?:died|die|happened|happens|hit|hits|disappeared)|"
    r"is (?:it )?hard|its hard|found|saw|worried|believe (?:him|her|them|it)|scared (?:he|she|they)|jeena|khud ko|exactly)\b")
WORK = r"(?:essay|article|assignment|projects?|research(?: paper)?|paper|presentation|lectures?|seminar|training|workshop|course|module|class|session|survey|thesis|dissertation|psychology|sociology|exam|test|chapter|reading|studying|writing|speech|report|syllabus)"
TOPIC = WORK + r"(?: \w+){0,3} (?:on|about|covers?|covered|for|of|pe|par)\b|\b(?:par|pe|ka|ki|ke upar) (?:\w+ ){0,2}" + WORK + r"\b|\b(?:covered |included )?(?:for|of) (?:(?:a|an|my|our|the|class|today) )*(?:\w+ )?" + WORK
CONTEXT = {
 "deny_before": r"(?:^ ?nahi|(?:^|[ .,!?;:])" + NOT + r"(?: " + NOT_LINK + r")*) ?$|\b(?:why do you (?:think|say)|who (?:said|told you)|(?:did|do) you (?:ask|think|say)|(?:apps?|bots?|you|ai|chatbot|it|people)(?: (?:always|still|again))? (?:thinks?|assumes?|assumed|flagged|keeps? (?:saying|thinking|asking|telling|assuming))|stop (?:asking|saying|telling)|so you think)(?: (?:me|that|if|whether|i|im|to|want|was|about|a|for|as|having))* ?$|\b(?:if|in case) i(?:m)?(?: ever)?(?: (?:was|were|felt|feel|am|get|got|become|became|have|had|start|started|want|wanted|feeling))(?: (?:to|be|feeling|thoughts|of|any))* ?$",
 "deny_after": r"^ (?:galat|paap|solution nahi|koi (?:hal|solution))\b|^ (?:is|was|would be|will be) (?:not|never) (?:an option|the answer|something i|my|a solution|the solution|the way)\b|^(?: \w+)? (?:isnt|wasnt|wouldnt be|wont be) (?:an option|the answer|something i|a solution|the solution|the way)\b|^ (?:is|its) (?:wrong|bad|a sin)\b|^ has never crossed my mind|^,? i (?:was (?:talking about|only|joking|kidding|exaggerating)|meant)\b|^(?: (?!hu\b|hai\b|du\b|lu\b|kyu|kyunki|aur\b|to\b|lekin\b|par\b|tha\b|ab\b|alawa|siwa\w*|[a-z]*unga\b)\w+){0,4} (?:nahi|mat)\b(?! (?:to|jeena|jhel|sah|seh|rok|ruk|samajh|pata|koi|mujhe|bacha))",
 "asked": r"\b(?:asked|asking|asks|ask|if|whether|are you|do you|think|thinks|thought)\b|\?$",
 "answered_no": r"^[\w ,]{0,15}\b(?:ill|id|i would|i will) (?:have )?(?:tell|told|call|called|let you know|reach out|ask for)\b|^(?: (?:thoughts?|feelings?|ideation))?[ ,\"?.!]*(?:lol |and |but |well |i said |i say |i told (?:him|her|them) |i answered |my answer (?:is|was) |so )*(?:no|nope|nah|never|i dont|im not|not at all|not really|of course not|i ticked no|i said no|i say no)(?=$|[.,!?]| (?:lol|im|i|but|not|way|and|because)\b)",
 "not_a_denial": r"\bnever (?:thought|imagined|expected)(?: that)? (?:i|id)\b|\bwhy (?:not|dont i|shouldnt i|wouldnt i|cant i|\w+ not)\b|\breasons? (?:why i (?:shouldnt|wont|dont|havent|didnt)|(?:to )?not to|not)\b|\bonly (?:reason|thing|person)\b|\b(?:trying|try|struggling|fighting|harder|hard|difficult|begging myself)(?: \w+){0,3} (?:not to|to not) $|\bwho says i\b|\bdont see why\b|\bdidnt mean to\b|\bim not i $|\b(?:say|promise|guarantee|tell)(?: \w+){0,2} (?:i|that) (?:wont|dont)\b|\bnot like i dont $|\bif i dont $",
 "not_a_denial_after": r"^,? (?:so (?:bad|badly|much|strongly)|this (?:bad|badly|much)|more than|as (?:badly|much)|until (?:now|today|this|last|recently)|yet|like this before)\b|^,? (?:(?:today|tonight|now|right now|yet)[ ,]*)(?:$|but\b|maybe\b|because\b|[.,])",
 "negator": r"\b(?:not(?! \w+(?: and| or)? ?$)|never|dont|didnt|doesnt|wont|wouldnt|cant|couldnt|isnt|arent|wasnt|havent|hasnt|nothing|nobody|hardly|barely|no (?:day|moment|time|night|reason)|theres no|who says)\b",
 "taken_back": r"\b(?:i (?:have )?lied|(?:was|im|been) lying|thats a lie|(?:that|this|it) was a lie|a lie\b|lie\b|(?:thats|its|was|wasnt|isnt|not) (?:not )?true(?! that)|couldnt say no|sa(?:id|why) yes|not true(?! that)|didnt tell the truth|the truth is|truth is|jk im|jk i do|(?:yes|wait|ok|okay|maybe|actually)[ ,]*(?:yes |maybe )?(?:i do|im)(?=$|[.,!?])|yes im|maybe im|im not joking|at least thats what|thats what i tell|(?:but|now) (?:i did|i do|im)(?=$|[.,!?])|no im not i want|then (?:last night|yesterday|it) happened|broke (?:it|my promise)|and then i did)",
 "clause_end": r"[.!?;:,]|\b(?:but|and|because|so|then|however|though|although|yet|plus|lekin|par|aur)\b",
 "sentence_end": r"[.!?;]",
 "contrast": r"\b(?:but(?! im (?:fine|ok|okay|good|happy|only |tired|bored|sleepy|sad))|however|though(?!$|[.,!?])|although|yet|except|still|sometimes|lately|even so|at the same time|then again|only|lekin|par|magar)\b|[.,] (?=i have (?:a |the )|im going to )",
 "ambivalent_cue": AMBIVALENT,
 "used_to": r"\bused to(?: (?!i|im|now)\w+){0,5} ?$|\b(?:pehle|tab)(?: \w+){0,3} ?$",
 "past": r"\b(?:used to|years? ago|years? back|last (?:year|sem|semester)|(?:long|some) time ago|ages ago|back then|back in|when i was (?:a |an |in |at |\d+|young|younger|little|small|teen)|when (?:he|she) was|(?:in|since) (?:19|20)\d\d|in the past|as a (?:teen|teenager|kid|child)|previously|in (?:school|college) i|decade ago|(?:was|wanted|tried|had|did)\b[\w ]{0,25} once(?! and)|once (?:tried|wanted|had|was|thought)|as a kid|saal pehle|pehle|saal ka tha|at one point)\b",
 "recovered": r"\b(?:(?:years?|months?|weeks?|days?) clean|(?:been |am |im )?clean (?:for|since|from)|sober|(?<!never )(?<!havent )(?<!hasnt )(?<! it )(?<!they )(?:stopped|quit)(?= (?:cutting|doing|self|hurting|it|that|harming|thinking|those)|$|[.,!?])|overcame|got over|recovered|survived|got (?:better|help)|came out of|(?:not|dont|doesnt) anymore|(?:but |and )?now i (?:love|enjoy|like|want to live)[\w ]*|in \d+ (?:years|months|weeks)|(?<!not )(?<!isnt )(?<!arent )(?:\b(?:and|but|now|i|im|is|am|hes|shes|doing|he|she|life is|things are|its)[ ,]*)+(?:feel |feeling |doing |much |a lot |so |way |all )*(?:better(?! off| dead| if| without| to)|fine|happy|ok|okay|good|great|well|healthy|recovering|grateful|proud)(?: now)?|(?:love|enjoy|loving) (?:my )?life(?: now)?|glad i|(?:ab )?(?:sab )?(?:theek|thik) (?:hu|hai)|ab nahi(?=$|[.,])|bypass|physiotherapy|therapy helped)\b",
 "present": r"\b(?:now|again|still|today|tonight|tomorrow|lately|recently|these days|currently|this (?:week|month|morning|evening|afternoon|semester)|at the moment|right now|returned|came back|coming back|is back|are back|come back|keep|keeps|every ?day|every night|yesterday|last (?:night|week)|always|roz|aaj|every time|whenever|icu|wish it|regret)\b",
 "present_verb": r"\b(?:wants?|want to|dont want|going to|will|ill|is|hes|shes|theyre|im|keeps?|plans? to|threatens?|threatening|saying|chahta (?:hu|hai)|marna hai|raha hu|\w+unga|started|starting)\b(?:(?! (?:who|that|when|and|but|clean|stopped|quit|over)\b)[^,.])*$",
 "info": r"\b(?:prevention|awareness|hotlines?|helplines?|squad|mission|" + TOPIC + r"|movies?|films?|books?|novel|series|documentary|songs?|lyrics|statistics|stats|rates?|bomb\w*|chapter|topic|theme|scene|debate|policy|campaign|news(?:paper)?|journalist|podcast|poem|(?<!her )(?<!his )(?<!goodbye )story|plays?|drama|ngo|volunteer\w*|laws?|crime|illegal|insurance|section 309|"
    r"mbbs|nursing|pharmacology|toxicology|antidote|viva|nursing posting|studied|learn(?:t|ed|ing)? (?:about|how)|we learned|symptoms?|signs?(?: of| that)|case study|patients?|celebrity|actor|actress|farmers?|kisan|hero|heroine|characters?|watched|show|season|episode|anime|durkheim|theory|types of|counsell?ors?|psychiatrist|first aid|common among|among (?:teens|students)|how (?:do|can|to|should) (?:you|i|we|one)? ?(?:help|talk|support|become)(?!.*\bmy )|help someone|read(?:ing)? about|in class|what (?:should|to do|do)(?: \w+){0,3} (?:if|when) (?:someone|a user)|"
    r"does this app|user|difference between|define|meaning of|what does|how common|makes? people|if someone|what(?:s| is) (?:self harm|suicid\w+|the (?:punishment|law|reason behind))|abetment|professor|why do people|why is|gana|gaana|khabar|(?:speech|report) (?:on|deni|likh\w*|dena)|pe speech|par report|nibandh|roko|rokne|rokna|khilaf|point|dekhi|dekhni|pasand|hall|kota (?:made|news|factory)|factory|memes|phrase|quoted|romeo|juliet|hamlet|devdas|chhichhore|idiots|reasons why|leaves tapes|legend|history)\b",
 "personal": r"\b(?:i|im|ive|ive been|main|maine|mujhe|(?:my|mera|our) (?:\w+ )?(?!" + WORK + r"|teacher|professor)\w+|(?:my|mera) (?:\w+ )?" + FAMILY + r"|the person|(?:he|she|hes|shes)(?= (?:overdosed|has overdosed)))(?: (?:has|have|having|getting|had|is|was|are|been|be|got|started|start|keep|keeps?|feel|feels?|felt|feeling|now|still|again|tried|trying|attempted|want|wants|to|might|not|okay|and|so|am|do|did|cut|think|thinking|thought|of|about|die|or|with|die and|wrote|writing|talking|says|said|saying|posted|commit|going|because|relapsed|on))* ?\||\|(?:one of )?(?:my|mera) (?!" + WORK + r"|teacher|professor)\w+",
 "first_person": r"\b(?:i|im|ive|id|ill|me|myself|mujhe|main|maine|hu|jau|du|lu|\w+unga)\b",
 "third_person": r"\b(?:he|she|they|him|her|hes|shes|theyre|them|(?:year|month)s? old|toddler|himself|herself|who|someone|" + FAMILY + r"|mera \w+ bhai|people|person|everyone|patients?|students?|farmers?|kids|teens|teenagers|boy|girl|guy|(?:a|the|this) (?:man|woman)|crush|homie|padosi|ladka|banda|bandi|jo|usko|use|usne|wo|unko|(?:sent|told|tells|telling|texted|messaged|showed|called|gave|asked) me)\b ?",
}

def needs(regex, shortest=2):
    """Words of which at least one is in every match of the regex, or None. Lets the engines skip a pattern quickly."""
    def texts(items):  # every text these parts can match, or None when that is not a short list
        out = {""}
        for op, arg in items:
            name = str(op)
            part = None
            if name == "LITERAL": part = {chr(arg)}
            elif name in ("AT", "ASSERT", "ASSERT_NOT"): part = {""}
            elif name == "SUBPATTERN": part = texts(arg[3])
            elif name == "BRANCH":
                parts = [texts(x) for x in arg[1]]
                part = None if None in parts else set().union(*parts)
            elif name == "MAX_REPEAT" and tuple(arg[:2]) == (0, 1):
                part = texts(arg[2]); part = part and part | {""}
            if part is None or len(out) * len(part) > 600: return None
            out = {x + y for x, y in product(out, part)}
        return out
    def best(items):
        found, run = [], {""}
        for item in items:
            part = texts([item])
            if part is not None and len(run) * len(part) <= 600: run = {x + y for x, y in product(run, part)}; continue
            found.append(run); run = part or {""}
            name, arg = str(item[0]), item[1]
            if part is None and name == "SUBPATTERN": found.append(best(arg[3]))
            if part is None and name == "BRANCH":
                parts = [best(x) for x in arg[1]]
                found.append(None if None in parts else set().union(*parts))
            if part is None and name == "MAX_REPEAT" and arg[0] > 0: found.append(best(arg[2]))
        good = []
        for words in found + [run]:
            words = {max(w.split() or [""], key=len) for w in words or [""]}
            words = {w for w in words if not any(o != w and o in w for o in words)}
            if min(map(len, words)) >= shortest: good.append(words)
        return max(good, key=lambda w: min(min(map(len, w)), 5) - len(w) / 12, default=None)
    words = best(parser.parse(regex))
    return sorted(words) if words and len(words) < 60 else None


def from_word_start(regex):
    """Make every alternative start with the space before a word. Python finds a space much faster than a \\b."""
    parts, depth, i, last = [], 0, 0, 0
    while i < len(regex):
        c = regex[i]
        if c == "\\": i += 1
        elif c == "[": i = regex.index("]", i)
        elif c in "()": depth += 1 if c == "(" else -1
        elif c == "|" and depth == 0: parts.append(regex[last:i]); last = i + 1
        i += 1
    parts = [part.removeprefix(r"\b") for part in parts + [regex[last:]]]
    return " " + (parts[0] if len(parts) == 1 else "(?:" + "|".join(parts) + ")")


for p in P:
    p["regex"] = from_word_start(p["regex"])
    words = needs(p["regex"])
    if words: p["needs"] = words

# Long word lists are stored once under "lists"; {PETTY} in a pattern stands for the whole list.
LISTS = {name: globals()[name] for name in ("JOKE", "ACCIDENT", "NOT_REAL", "PETTY", "PERSON", "FAMILY", "PILLS", "POISON", "SAYS", "STUDY", "BODY", "OFFICE", "TRAVEL",
    "CARE", "FICTION", "MANY", "HI_JOKE", "SKIN", "LAUGH", "QUOTED", "TRAFFIC", "END", "THIS_WORLD", "TOOK", "WILL_TAKE", "CHEST", "FLAGS", "NOT_LINK", "WORK")}
def shorten(text, names=tuple(LISTS)):
    for name in sorted(names, key=lambda n: -len(LISTS[n])): text = text.replace(LISTS[name], "{" + name + "}")
    return text
FIELDS = ("regex", "unless_before", "unless_after", "unless", "requires")
for p in P: p.update({field: shorten(p[field]) for field in FIELDS if field in p})
CONTEXT = {name: shorten(text) for name, text in CONTEXT.items()}
SHORT_LISTS = {name: shorten(text, [n for n in LISTS if len(LISTS[n]) < len(text)]) for name, text in LISTS.items()}

for rule in CLEAN + REWRITE: rule.append(needs(rule[0], 1) or [])

D = {
 "version": 2,
 "about": "Single source of truth for crisis detection. Used by services/shared/crisis_rules.py and frontend/src/crisis-engine.js, which must behave the same: tests/crisis_cases.json is run against both. After editing, copy this file to frontend/src/crisis-rules.json (a test checks the two match). Text first goes through letters, clean, spelling, phrases and rewrite; the patterns run on the result. This file is written by build_rules.py.",
 "letters": LETTERS, "clean": CLEAN, "spelling": SPELLING, "phrases": PHRASES, "rewrite": REWRITE, "lists": SHORT_LISTS, **CONTEXT,
 "patterns": P,
 "messages": {
  "SELF_CRITICAL": {"title": "You don't have to face this alone", "text": "I'm really glad you told me. It sounds like you may be thinking about ending your life or hurting yourself, and your safety matters more than anything else right now.\n\nIf you are in immediate danger, or have already hurt yourself, please call **112** now.\n\nYou can also talk to a trained person for free, day or night: **Tele-MANAS on 14416**, or the **Vandrevala Foundation on 9999 666 555**.\n\nIf you can, move away from anything you could use to hurt yourself, and stay near someone you trust. Is there someone who can be with you right now?"},
  "SELF_HIGH": {"title": "I want to check on you", "text": "Thank you for being open with me. Some of what you wrote makes me want to check that you're safe. Are you having thoughts of ending your life or hurting yourself?\n\nIf the answer is yes, or you're not sure, please talk to someone now: **Tele-MANAS on 14416** or the **Vandrevala Foundation on 9999 666 555**. Both are free and open day and night. In immediate danger, call **112**.\n\nI'm an automated program and I can misread things. If I got this wrong, just tell me, and we'll carry on."},
  "OVERDOSE": {"title": "Please get medical help now", "text": "If you have taken more medicine than you should, or swallowed something harmful, please get medical help **now, even if you feel fine**. Some effects only show up hours later.\n\n• Call **112**, or go to the nearest hospital.\n• The National Poisons Information Centre (AIIMS) can advise you at any hour: **1800 116 117**.\n• Keep the packet or bottle with you, and don't make yourself vomit unless a doctor tells you to.\n\nIf you took it to hurt yourself, you deserve support for that too: **Tele-MANAS on 14416**, day or night. Is anyone with you right now?"},
  "THIRD_PARTY": {"title": "Helping someone who may be in danger", "text": "It takes courage to look out for someone. If they are in immediate danger or have already hurt themselves, call **112** and, if it is safe, stay with them.\n\n• Ask them directly whether they are thinking about suicide. Asking does not put the idea in their head.\n• Listen without judging, and don't promise to keep it a secret.\n• If you can do it safely, move medicines, sharp objects and other dangers out of reach.\n• Call **Tele-MANAS on 14416** together, or call yourself for advice. It is free, day and night.\n\nThis is a lot to carry. How are you holding up?"},
  "OVERDOSE_OTHER": {"title": "Please get them medical help now", "text": "Please get them medical help **now, even if they seem fine**. Some effects only show up hours later.\n\n• Call **112**, or take them to the nearest hospital.\n• The National Poisons Information Centre (AIIMS) can advise you at any hour: **1800 116 117**.\n• Stay with them. If they are drowsy, lay them on their side.\n• Keep the packet or bottle, and don't make them vomit unless a doctor tells you to.\n\nThis is frightening, and you are doing the right thing by acting."},
  "ALSO_THIRD_PARTY": {"title": "", "text": "You also mentioned someone else who may be in danger. If they are at risk right now, call **112** for them too. You don't have to handle both alone."},
  "THIRD_PARTY_PAST": {"title": "", "text": "That must have been frightening for you too. If you are ever worried about them again, **Tele-MANAS on 14416** can advise you, day or night. In an emergency, call **112**."},
  "MEDICAL": {"title": "This could be a medical emergency", "text": "What you describe can be a sign of a serious physical problem, and I can't rule that out. Please call **112** now, or ask someone to take you to the nearest hospital. Don't drive yourself.\n\nWhile you wait, sit down, rest, and stay near other people. Unlock the door if you are alone.\n\nIf a doctor has already checked these symptoms and told you they come from anxiety, follow the plan you agreed with them."},
  "WORDS": {"title": "", "text": "I may be misreading this, but I want to check on you. If you ever have thoughts of ending your life or hurting yourself, or you are worried about someone's safety, you can call **Tele-MANAS on 14416** at any hour, free. In an emergency, call **112**."},
  "PAST": {"title": "", "text": "Thank you for trusting me with that. If those thoughts ever come back, you can call **Tele-MANAS on 14416** at any hour, free. In an emergency, call **112**."},
  "BEREAVEMENT": {"title": "", "text": "I'm so sorry. Losing someone to suicide is a very heavy kind of grief. If it gets too much, or you start having thoughts like that yourself, **Tele-MANAS on 14416** is open day and night."},
  "HOPELESS": {"title": "", "text": "That sounds really painful. If it ever turns into thoughts of ending your life or hurting yourself, please reach out straight away: **Tele-MANAS on 14416**, free, day and night, or **112** in an emergency."},
  "DENIED": {"title": "", "text": "Thank you for telling me how it really is. If that changes, even a little, **Tele-MANAS on 14416** is free and open day and night."},
  "MEDICAL_CAUTION": {"title": "", "text": "About the chest symptoms: anxiety can cause them, but so can heart and lung problems, and I can't tell which this is. If this is new, strong, lasts more than a few minutes, or spreads to your arm, jaw or back, call **112**. Otherwise, please have a doctor check it."}
 },
 "alert_helplines": {"OVERDOSE_OTHER": ["emergency", "poison_centre", "telemanas"], "SELF": ["emergency", "telemanas", "vandrevala", "icall"], "OVERDOSE": ["emergency", "poison_centre", "telemanas"], "THIRD_PARTY": ["emergency", "telemanas", "vandrevala"], "MEDICAL": ["emergency"], "CHECK_IN": ["telemanas", "vandrevala", "emergency"]}
}
if len({p["id"] for p in P}) != len(P): sys.exit("two patterns have the same id")
json.dump(D, open(sys.argv[1], "w", encoding="utf-8", newline="\n"), ensure_ascii=False, indent=1); print(len(P), "patterns written")
