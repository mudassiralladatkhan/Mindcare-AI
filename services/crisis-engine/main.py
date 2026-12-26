"""MindCare AI: crisis check (port 8005).

The decision comes from the shared rules in services/shared/crisis_rules.py. A trained model can be added as a
second opinion by setting CRISIS_MODEL_PATH. It can only raise a careful alert, never cancel one.
"""
import os
import re
import sys
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timezone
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

logger = setup_logging("crisis-engine")

FLAG_FROM = 0.45  # the same limit as the classifier: missing someone in danger is worse than asking once too often

# "suicide", "Suicidal", "self_harm" and "crisis" mean risk; "non-suicidal" and "no crisis" do not.
_RISK_LABEL = re.compile(r"^(?!non|not\b|no\b).*(?:suicid|crisis|self harm)")


def risk_label_ids(id2label: Dict[int, str]) -> List[int]:
    """Which outputs of the model mean risk, judged by their names and never by their position."""
    return [int(i) for i, name in id2label.items() if _RISK_LABEL.match(re.sub(r"[\W_]+", " ", str(name)).strip().lower())]


def split_into_parts(tokens: List[int], size: int = 48, overlap: int = 16) -> List[List[int]]:
    """Overlapping parts that together cover every token. Short, because calm text around it hides an alarming sentence."""
    return [tokens[start:start + size] for start in range(0, max(len(tokens) - overlap, 1), size - overlap)]


class CrisisModel:
    """A trained text classifier with at least one label that names a risk."""

    def __init__(self, folder: Path):
        # Imported here because these libraries are large and most installations have no crisis model.
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        torch.set_num_threads(2)  # more threads were slower on a busy computer (see the classifier)
        self._torch = torch
        self._tokenizer = AutoTokenizer.from_pretrained(str(folder), local_files_only=True)
        self._model = AutoModelForSequenceClassification.from_pretrained(str(folder), local_files_only=True).eval()
        self._risk_ids = risk_label_ids(self._model.config.id2label)
        if not self._risk_ids:
            raise ValueError("none of the model's labels names a crisis, so its answers cannot be understood")
        self.risk("This is a test.")  # a model that cannot answer should fail now, not on a real message

    def risk(self, text: str) -> float:
        """The highest risk found in any part of the text. Long texts are read in overlapping parts."""
        begin, end = self._tokenizer.cls_token_id, self._tokenizer.sep_token_id
        risks = []
        for part in split_into_parts(self._tokenizer(text, add_special_tokens=False)["input_ids"]):
            with self._torch.no_grad():
                logits = self._model(input_ids=self._torch.tensor([[begin, *part, end]])).logits
            risks.append(float(self._torch.softmax(logits, dim=-1)[0, self._risk_ids].sum()))
        if any(not 0 <= risk <= 1.001 for risk in risks):  # also catches "not a number"
            raise ValueError("the model gave an impossible probability")
        return min(max(risks), 1.0)


def load_model() -> tuple[str, Optional[CrisisModel]]:
    """("not_installed", None), ("ready", model) or ("failed", None)."""
    configured = (os.getenv("CRISIS_MODEL_PATH") or "").strip()
    if not configured:
        return "not_installed", None
    try:
        return "ready", CrisisModel(PROJECT_ROOT / Path(configured).expanduser())
    except Exception:  # a broken torch install can raise almost anything; the rules must keep working
        logger.exception("CRISIS_MODEL_PATH is set, but the crisis model could not be loaded. Only the rules are working.")
        return "failed", None


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.model_status, app.state.model = load_model()
    yield


app = FastAPI(title="MindCare crisis check", lifespan=lifespan)


Text = Annotated[str, Field(max_length=5000)]


class CheckRequest(BaseModel):
    text: Text


class BatchRequest(BaseModel):
    texts: List[Text] = Field(max_length=50)


def second_opinion(text: str) -> Optional[float]:
    """The risk the optional model sees, or None when there is no model or it could not answer."""
    if app.state.model is None:
        return None
    try:
        risk = app.state.model.risk(text)
        app.state.model_status = "ready"
        return risk
    except Exception:
        app.state.model_status = "failed"  # shown in the reply and by /health until the model works again
        logger.exception("The crisis model could not read a message. The rules were used alone.")
        return None


def check(text: str) -> Dict[str, Any]:
    result = crisis_rules.check_text(text)
    # When the rules already found a crisis, asking the model could only delay the alert.
    risk = second_opinion(text) if text.strip() and not result.detected else None
    flagged = None if risk is None else risk >= FLAG_FROM
    # "I am not suicidal" is a clear denial and is respected. A denial followed by "but ..." is CHECK_IN, not SAFE:
    # that is an unclear message, and there the model is listened to.
    clear_denial = result.denied and result.level == "SAFE"
    if flagged and not clear_denial:
        result = replace(crisis_rules.possible_risk("MODEL"), denied=result.denied, medical_caution=result.medical_caution)
    return {
        "crisis_detected": result.detected,
        "level": result.level,
        "category": result.category,
        "trigger_type": result.kind,
        "trigger_matched": result.matched,
        "denied": result.denied,
        "medical_caution": result.medical_caution,
        "alert": crisis_rules.build_alert(result),
        "model": {"status": app.state.model_status, "flagged": flagged, "confidence": None if risk is None else round(risk, 4)},
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/health")
def health() -> Dict[str, Any]:
    status = app.state.model_status
    return {"status": "degraded" if status == "failed" else "healthy", "service": "crisis-engine", "rules": "ready", "model": status}


@app.get("/crisis/helplines")
def helplines() -> Dict[str, Any]:
    return {"helplines": crisis_rules.public_helplines(list(crisis_rules.HELPLINES))}


# Plain "def" on purpose: FastAPI runs these in a worker thread, so a slow model never blocks other requests.
@app.post("/crisis/check")
def crisis_check(request: CheckRequest) -> Dict[str, Any]:
    return check(request.text)


@app.post("/crisis/batch")
def crisis_batch(request: BatchRequest) -> Dict[str, Any]:
    return {"results": [check(text) for text in request.texts], "count": len(request.texts)}


if __name__ == "__main__":
    run_service(app, 8005)
