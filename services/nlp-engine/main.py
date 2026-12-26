"""MindCare AI: language service (port 8002).

It lists the symptoms, warning signs and habits a message mentions, and measures its tone. VADER (tone) and spaCy
(names and base words) are optional: without them those fields are empty, and /health says so.
"""
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Dict, List

_HERE = Path(__file__).resolve().parent
for _folder in (_HERE, _HERE.parent / "shared"):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))

from fastapi import FastAPI
from pydantic import BaseModel, Field

import language_rules as rules
from settings import run_service, setup_logging

logger = setup_logging("nlp-engine")


def load_vader():
    """The tone meter, or None. A missing or broken package must not stop the service."""
    try:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
        return SentimentIntensityAnalyzer()
    except Exception:
        logger.warning("VADER is not available, so no tone is measured.", exc_info=True)
        return None


def load_spacy():
    """The English spaCy model, or None. A missing or broken package must not stop the service."""
    try:
        import spacy
        return spacy.load("en_core_web_sm")
    except Exception as error:
        logger.warning("spaCy is not available, so names and base words are left out (%s).", type(error).__name__)
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.vader, app.state.spacy = load_vader(), load_spacy()
    yield


app = FastAPI(title="MindCare language service", lifespan=lifespan)

Text = Annotated[str, Field(max_length=5000)]


class AnalyzeRequest(BaseModel):
    text: Text


class BatchRequest(BaseModel):
    texts: List[Text] = Field(max_length=50)


def with_few_emojis(text: str, emojis: Dict[str, str]) -> str:
    """The text with only its first 50 emojis. VADER turns each one into words and needs many seconds for thousands."""
    kept, seen = [], 0
    for character in text:
        seen += character in emojis
        if seen <= 50 or character not in emojis:
            kept.append(character)
    return "".join(kept)


def tone(text: str) -> Dict[str, Any]:
    if app.state.vader is None or not text.strip():
        return {"sentiment_vader": None, "sentiment_label": "UNKNOWN", "sentiment_detail": None}
    # VADER only understands the straight apostrophe, and phones type the curly one.
    scores = app.state.vader.polarity_scores(with_few_emojis(text.replace("\u2019", "'"), app.state.vader.emojis))
    compound = round(scores["compound"], 4)
    label = "POSITIVE" if compound >= 0.05 else "NEGATIVE" if compound <= -0.05 else "NEUTRAL"
    detail = {"positive": scores["pos"], "neutral": scores["neu"], "negative": scores["neg"], "compound": compound}
    return {"sentiment_vader": compound, "sentiment_label": label, "sentiment_detail": detail}


def words_and_names(text: str) -> Dict[str, Any]:
    if app.state.spacy is None:
        return {"tokens": [], "entities": []}
    doc = app.state.spacy(text)  # the original text: names are recognised by their capital letters
    return {
        "tokens": [t.lemma_.lower() for t in doc if not (t.is_stop or t.is_punct or t.is_space)],
        "entities": [{"text": e.text, "label": e.label_} for e in doc.ents],
    }


def analyze(text: str) -> Dict[str, Any]:
    plain = rules.plain(text)
    symptoms = rules.find(rules.SYMPTOMS, plain)
    risk_behaviors = rules.find(rules.RISK_BEHAVIORS, plain)
    patterns = rules.find(rules.PATTERNS, plain)
    return {
        "symptoms": symptoms,
        "risk_behaviors": risk_behaviors,
        "intent": rules.intent_of(plain, patterns, symptoms, risk_behaviors),
        "patterns_detected": patterns,
        "polyvagal_hint": rules.polyvagal_hint(plain, symptoms),
        **tone(text),
        **words_and_names(text),
        "word_count": len(text.split()),
    }


@app.get("/health")
def health() -> Dict[str, Any]:
    has_vader, has_spacy = app.state.vader is not None, app.state.spacy is not None
    missing = [name for name, ready in (("tone", has_vader), ("names", has_spacy)) if not ready]
    detail = "Everything is ready." if not missing else f"The word rules are ready. Not measured: {' and '.join(missing)}."
    return {"status": "healthy" if has_vader else "degraded", "service": "nlp-engine", "vader": has_vader, "spacy": has_spacy, "detail": detail}


# Plain "def" on purpose: FastAPI runs these in a worker thread, so a long text never blocks other requests.
@app.post("/nlp/analyze")
def nlp_analyze(request: AnalyzeRequest) -> Dict[str, Any]:
    return analyze(request.text)


@app.post("/nlp/batch")
def nlp_batch(request: BatchRequest) -> Dict[str, Any]:
    return {"results": [analyze(text) for text in request.texts], "count": len(request.texts)}


if __name__ == "__main__":
    run_service(app, 8002)
