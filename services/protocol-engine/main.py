"""Reply service (port 8004): writes the later replies in a chat and chooses an exercise that fits."""
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Literal, Optional

_HERE = Path(__file__).resolve().parent
for _folder in (_HERE, _HERE.parent / "shared"):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import protocol_ai
from crisis_rules import build_alert, check_text, possible_risk
from protocol_exercises import EXERCISES, FRAMEWORKS, find_exercise
from protocol_replies import Turn, choose_reply
from settings import run_service, setup_logging

setup_logging("protocol-engine")

SAFETY_LINE = ("If you are in danger or thinking about hurting yourself, please call **112**, "
               "or **Tele-MANAS on 14416**. It is free, day and night.")


class Exercise(BaseModel):
    id: str
    title: str
    framework: str
    steps: List[str]
    reflection_prompt: str
    caution: Optional[str]


class Video(BaseModel):
    title: str
    channel: str
    url: str
    topic: str
    note: str


class GeneratedReply(BaseModel):
    response_text: str
    framework_used: str
    intervention_type: str
    exercise: Optional[Exercise] = None
    recommended_video: Optional[Video] = None
    generated_by: Literal["rules", "openai"] = "rules"
    alert: Optional[dict] = None


class ExerciseRequest(BaseModel):
    exercise_id: str = Field(max_length=100, description="An id from GET /protocol/exercises", examples=list(EXERCISES))


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.ai = protocol_ai.connect()
    yield
    if app.state.ai:
        await app.state.ai.close()


app = FastAPI(title="MindCare reply service", lifespan=lifespan)


@app.get("/health")
async def health() -> dict:
    ai = app.state.ai
    if not ai:
        detail = "Replies come from the built-in rules. No outside AI is set up."
    elif ai.last_call_failed:
        detail = "An outside AI (OpenAI) is set up, but it did not answer the last time. Replies come from the built-in rules when that happens."
    else:
        detail = "An outside AI (OpenAI) is set up. It is used only for people who allow it."
    return {"status": "healthy", "service": "protocol-engine", "external_ai": ai is not None, "detail": detail}


@app.get("/protocol/frameworks")
async def frameworks() -> dict:
    return {"frameworks": [{"name": name, "description": text} for name, text in FRAMEWORKS.items()]}


@app.get("/protocol/exercises")
async def exercises() -> dict:
    return {"exercises": list(EXERCISES.values())}


@app.post("/protocol/exercise", response_model=Exercise)
async def exercise(request: ExerciseRequest):
    found = find_exercise(request.exercise_id)
    if not found:
        raise HTTPException(status_code=404, detail=f"There is no exercise with that id. Available: {', '.join(EXERCISES)}.")
    return found


@app.post("/protocol/generate", response_model=GeneratedReply)
async def generate(turn: Turn):
    crisis = check_text(turn.patient_message)
    if not crisis.detected and (turn.condition == "suicidal" or turn.severity == "critical"):
        crisis = possible_risk("MODEL")
    if crisis.detected:
        alert = build_alert(crisis)
        return GeneratedReply(response_text=alert["message"], framework_used="Crisis support", intervention_type="CRISIS_SUPPORT", alert=alert)

    reply = choose_reply(turn)
    text, written_by = reply.text, "rules"
    if turn.allow_external_ai and app.state.ai and not reply.fixed_text:
        answer, saw_danger = await app.state.ai.write(turn, reply)
        if answer:
            text, written_by = "\n\n".join([answer, *reply.needed_notes]), "openai"
        elif saw_danger:
            text += "\n\n" + SAFETY_LINE
    return GeneratedReply(
        response_text=text,
        framework_used=reply.framework,
        intervention_type=(reply.exercise["id"] if reply.exercise else reply.situation).upper(),
        exercise=reply.exercise,
        recommended_video=reply.video,
        generated_by=written_by,
    )


if __name__ == "__main__":
    run_service(app, 8004)
