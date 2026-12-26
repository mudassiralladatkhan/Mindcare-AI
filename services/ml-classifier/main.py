"""MindCare AI: condition classifier (port 8003).

It suggests which kind of difficulty a message sounds like. This is a guess about words, never a diagnosis.
The trained BERT model does the work when its files are present; otherwise a few careful keyword rules do.
"""
import os
import re
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Dict, List, Optional

_HERE = Path(__file__).resolve().parent
for _folder in (_HERE, _HERE.parent / "shared"):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))

from fastapi import FastAPI
from pydantic import BaseModel, Field

import crisis_rules
from settings import PROJECT_ROOT, run_service, setup_logging

logger = setup_logging("ml-classifier")

LABELS = {"Normal", "Depression", "Suicidal", "Anxiety", "Stress", "Bipolar", "Personality Disorder"}

# A label needs at least this probability to be named, and Suicidal raises the flag from here even when another
# label is higher. Below it the honest answer is "Unclear".
CLEAR_FROM = 0.45

# Long texts are read in short parts, because calm sentences around it hide an alarming one from the model. In our
# trial with a suicidal sentence inside everyday chat, parts of 48 tokens found 41 of 60 and parts of 256 only 26.
PART_TOKENS = 48
OVERLAP_TOKENS = 16  # so that a sentence cut by one part is mostly whole in the next
PARTS_AT_ONCE = 8  # keeps memory use small when many long texts arrive together


# --- The trained model ---------------------------------------------------------------------------------------------

class ModelProblem(Exception):
    """A reason the model cannot be used, worded so that it can be shown on the health page."""


def model_folder() -> Path:
    """The folder with the trained model. Raises ModelProblem unless it holds a config and real weights."""
    configured = (os.getenv("MODEL_PATH") or "").strip()
    folder = PROJECT_ROOT / (Path(configured).expanduser() if configured else "models/mindcare-model-final")
    weights = [*folder.glob("*.safetensors"), *folder.glob("pytorch_model*.bin")]
    if not (folder / "config.json").is_file() or not weights:
        raise ModelProblem("The AI model files were not found.")
    # Without Git LFS, Git downloads a text note of about 130 bytes in place of each large file.
    if any(file.stat().st_size < 10_000 for file in weights):
        raise ModelProblem("The AI model file is only a Git LFS placeholder. Run 'git lfs pull' to download it.")
    return folder


def label_names(id2label: Dict[Any, str]) -> List[str]:
    """The model's own label names in output order. Refuses names we do not know rather than guessing the order."""
    names = [id2label[key] for key in sorted(id2label, key=int)]
    if len(set(names)) != len(names) or not set(names) <= LABELS or "Suicidal" not in names:
        raise ModelProblem("The AI model's labels are not ones this app knows.")
    return names


def split_into_parts(tokens: List[int]) -> List[List[int]]:
    """Overlapping parts that together cover every token.

    Done by hand because the tokenizer's own option for this (return_overflowing_tokens) silently returned only the
    first two parts of a long text when we measured it.
    """
    step = PART_TOKENS - OVERLAP_TOKENS
    return [tokens[start:start + PART_TOKENS] for start in range(0, max(len(tokens) - OVERLAP_TOKENS, 1), step)]


class BertClassifier:
    def __init__(self, folder: Path):
        # Imported here so that a missing or broken torch install cannot stop the service from starting.
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        # More threads get in each other's way when the computer is busy: we measured 2 seconds for "hello" with four
        # threads and 0.1 seconds with two.
        torch.set_num_threads(2)
        self._torch = torch
        self._device = "cuda" if torch.cuda.is_available() else "cpu"
        self._tokenizer = AutoTokenizer.from_pretrained(str(folder), local_files_only=True)
        model = AutoModelForSequenceClassification.from_pretrained(str(folder), local_files_only=True)
        self._labels = label_names(model.config.id2label)
        self._model = model.to(self._device).eval()
        self.read("This is a test.")  # a model that cannot answer should fail now, not on a real message

    def read(self, text: str) -> List[Dict[str, float]]:
        """The probability of every label, for each overlapping part of the text."""
        parts = split_into_parts(self._tokenizer(text, add_special_tokens=False)["input_ids"])
        begin, end = self._tokenizer.cls_token_id, self._tokenizer.sep_token_id
        rows: List[List[float]] = []
        with self._torch.no_grad():
            for start in range(0, len(parts), PARTS_AT_ONCE):
                some = [[begin, *part, end] for part in parts[start:start + PARTS_AT_ONCE]]
                batch = self._tokenizer.pad({"input_ids": some}, return_tensors="pt").to(self._device)
                rows += self._torch.softmax(self._model(**batch).logits, dim=-1).cpu().tolist()
        if any(not 0 <= value <= 1.001 for row in rows for value in row):  # also catches "not a number"
            raise ValueError("the model gave impossible probabilities")
        return [dict(zip(self._labels, row)) for row in rows]


def load_bert() -> tuple[Optional[BertClassifier], str]:
    """The model, or None with the reason in plain words. Never raises."""
    try:
        return BertClassifier(model_folder()), "The AI model is ready."
    except ModelProblem as problem:
        logger.warning("%s Using keyword rules.", problem)
        return None, f"{problem} Simple keyword rules are used instead."
    except Exception:  # a broken torch install or a full graphics card can raise almost anything
        logger.exception("The AI model could not be loaded. Using keyword rules.")
        return None, "The AI model could not be started. Simple keyword rules are used instead."


def combine(parts: List[Dict[str, float]]) -> Dict[str, float]:
    """One set of probabilities for the whole text.

    Suicidal uses its highest part, so that one sentence at the end of a long message is not averaged away.
    """
    scores = {label: sum(part[label] for part in parts) / len(parts) for label in parts[0]}
    scores["Suicidal"] = max(part["Suicidal"] for part in parts)
    total = sum(scores.values())
    return {label: score / total for label, score in scores.items()}


def classify_with_bert(bert: BertClassifier, text: str) -> Dict[str, Any]:
    parts = bert.read(text)
    probabilities = combine(parts)
    best = max(probabilities, key=probabilities.get)
    clear = probabilities[best] >= CLEAR_FROM
    # The flag uses the highest part itself. In a long text, dividing by the total could hide a clear warning.
    risk = max(part["Suicidal"] for part in parts)
    return {
        "condition": best if clear else "Unclear",
        "confidence": round(probabilities[best], 4) if clear else None,
        "probabilities": {label: round(value, 4) for label, value in probabilities.items()},
        "source": "bert",
        "suicide_risk": {"probability": round(risk, 4), "flagged": risk >= CLEAR_FROM},
        "parts_read": len(parts),
    }


# --- Keyword rules, used when the model is not available -----------------------------------------------------------

# Only what people say about themselves counts, with nothing but these words in between. "I am so depressed" names a
# condition; "I am not depressed", "my friend is depressed" and "a test on depression" do not.
_ABOUT_ME = (
    r"\b(?:im|i feel|i felt|i have|ive|i get|i keep|i suffer from|i struggle with|i was diagnosed with|feeling)"
    r"(?: (?:so|very|really|extremely|quite|just|still|also|always|constantly|often|completely|totally|feeling|been|being|getting|"
    r"having|had|got|bad|severe|constant|terrible|too|much|such|under|dealing with|struggling with|suffering from|living with|"
    r"diagnosed with|a lot of|lots of|a(?= (?:bad|severe|panic|manic|borderline|personality))))*(?: \w+ and)? "
)
_CONDITION_WORDS = {
    "Depression": r"(?:depressed|depression|hopeless|worthless)",
    "Anxiety": r"(?:anxious|anxiety|panicky|panicking|panic(?: attacks?)?)",
    "Stress": r"(?:stressed|stress|burnt out|burned out|burnout)(?! (?:free|test|ball))",
    "Bipolar": r"(?:bipolar|manic episodes?|mania|hypomania)",
    "Personality Disorder": r"(?:borderline personality(?: disorder)?|personality disorder|bpd)",
}
_CONDITIONS = {
    name: re.compile(rf"{_ABOUT_ME}{words}\b|\bmy {words} (?:is|has been|gets|keeps)(?: (?:so|very|really|too|getting|much))* "
                     r"(?:bad|worse|worst|severe|high|terrible|awful|unbearable|much|back)\b")
    for name, words in _CONDITION_WORDS.items()
}
# The whole message has to say it. "I feel fine. My mother died" is not a clear "Normal".
_FEELS_WELL = re.compile(
    r"\W*(?:(?:hi|hello|hey|yes|yeah|thanks|thank you|today)\W+)*(?:im|i feel|feeling)"
    r"(?: (?:so|very|really|quite|pretty|feeling|doing|much|all|just))* "
    r"(?:good|great|fine|well|happy|calm|relaxed|peaceful|okay|ok|better)"
    r"(?:\W+(?:and (?:calm|happy|relaxed|good|fine)|today|now|these days|again|thanks|thank you))*\W*"
)


def _plain(text: str) -> str:
    """Lower case, without apostrophes, "I am" and "I'm" alike, one space between words."""
    text = re.sub(r"['\u2018\u2019\u02bc`\u00b4]", "", text.lower())
    return re.sub(r"\s+", " ", re.sub(r"\bi (?:a )?m\b|\bi am\b", "im", re.sub(r"\s+", " ", text.replace("-", " "))))


def classify_with_keywords(text: str) -> Dict[str, Any]:
    """Name a condition only when the words are clear. There is no confidence, because nothing was measured."""
    crisis = crisis_rules.check_text(text)
    flagged = crisis.detected and crisis.category == "SELF"
    plain = _plain(text)
    named = {name: len(pattern.findall(plain)) for name, pattern in _CONDITIONS.items()}
    condition = "Unclear"
    if flagged:
        condition = "Suicidal"
    elif any(named.values()):
        condition = max(named, key=named.get)
    elif _FEELS_WELL.fullmatch(plain) and crisis.level == "SAFE":
        condition = "Normal"
    return {
        "condition": condition,
        "confidence": None,
        "probabilities": {},
        "source": "keyword_rules",
        "suicide_risk": {"probability": None, "flagged": flagged},
        "parts_read": 1,
    }


# --- The service ---------------------------------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.bert, app.state.detail = load_bert()
    yield


app = FastAPI(title="MindCare condition classifier", lifespan=lifespan)

Text = Annotated[str, Field(max_length=5000)]


class ClassifyRequest(BaseModel):
    text: Text


class BatchRequest(BaseModel):
    texts: List[Text] = Field(max_length=32)


def classify(text: str) -> Dict[str, Any]:
    started = time.perf_counter()
    result = None
    if app.state.bert is not None and text.strip():
        try:
            result = classify_with_bert(app.state.bert, text)
        except Exception:
            logger.exception("The AI model could not read a message. Keyword rules were used for it.")
    if result is None:
        result = classify_with_keywords(text)
    return {**result, "inference_time_ms": round((time.perf_counter() - started) * 1000, 2)}


@app.get("/health")
def health() -> Dict[str, Any]:
    loaded = app.state.bert is not None
    return {"status": "healthy" if loaded else "degraded", "service": "ml-classifier", "model_loaded": loaded,
            "source": "bert" if loaded else "keyword_rules", "detail": app.state.detail}


# Plain "def" on purpose: FastAPI runs these in a worker thread, so a slow model never blocks other requests.
@app.post("/classify/condition")
def classify_condition(request: ClassifyRequest) -> Dict[str, Any]:
    return classify(request.text)


@app.post("/classify/batch")
def classify_batch(request: BatchRequest) -> Dict[str, Any]:
    return {"results": [classify(text) for text in request.texts], "count": len(request.texts)}


if __name__ == "__main__":
    run_service(app, 8003)
