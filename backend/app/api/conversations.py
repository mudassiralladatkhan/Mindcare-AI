"""Conversations API: CRUD, natural chat, SSE streaming, and Level 2 summaries."""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from app.api.deps import ConsentedUser, CurrentUser, DB
from app.models.entities import Conversation, ConversationSummary, Message
from app.services.conversation_service import process_turn, stream_turn

router = APIRouter(prefix="/api/v2/conversations", tags=["conversations"])


class CreateConversationIn(BaseModel):
    title: str = Field("New conversation", min_length=1, max_length=160)


class SendMessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=5000)
    provider: Optional[str] = Field(None, pattern="^(auto|openai|gemini|local|rules)$")
    mood_score: Optional[int] = Field(None, ge=1, le=10)
    distress_score: Optional[int] = Field(None, ge=1, le=10)


async def _owned_conversation(db, user: CurrentUser, conversation_id: uuid.UUID) -> Conversation:
    conv = await db.get(Conversation, conversation_id)
    if conv is None or conv.user_id != user.user_id:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return conv


@router.get("")
async def list_conversations(user: CurrentUser, db: DB):
    rows = (
        await db.scalars(
            select(Conversation)
            .where(Conversation.user_id == user.user_id)
            .order_by(desc(Conversation.updated_at))
            .limit(50)
        )
    ).all()
    return {
        "conversations": [
            {
                "conversation_id": str(c.conversation_id),
                "title": c.title,
                "status": c.status,
                "crisis_flagged": c.crisis_flagged,
                "message_count": c.message_count,
                "started_at": c.started_at.isoformat(),
                "updated_at": c.updated_at.isoformat(),
            }
            for c in rows
        ]
    }


@router.post("", status_code=201)
async def create_conversation(
    body: CreateConversationIn,
    db: DB,
    user: ConsentedUser,
):
    conv = Conversation(user_id=user.user_id, title=body.title.strip())
    db.add(conv)
    await db.commit()
    return {
        "conversation_id": str(conv.conversation_id),
        "title": conv.title,
        "status": conv.status,
        "started_at": conv.started_at.isoformat(),
    }


@router.get("/{conversation_id}")
async def get_conversation(conversation_id: uuid.UUID, user: CurrentUser, db: DB):
    conv = await _owned_conversation(db, user, conversation_id)
    msgs = (
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conv.conversation_id)
            .order_by(Message.position)
        )
    ).all()
    summary = await db.scalar(
        select(ConversationSummary).where(ConversationSummary.conversation_id == conv.conversation_id)
    )
    return {
        "conversation": {
            "conversation_id": str(conv.conversation_id),
            "title": conv.title,
            "crisis_flagged": conv.crisis_flagged,
            "message_count": conv.message_count,
            "updated_at": conv.updated_at.isoformat(),
        },
        "messages": [
            {
                "message_id": str(m.message_id),
                "position": m.position,
                "sender": m.sender,
                "content": m.content,
                "provider": m.provider,
                "model": m.model_name,
                "metadata": m.metadata_json,
                "created_at": m.created_at.isoformat(),
            }
            for m in msgs
        ],
        "summary": summary
        and {
            "summary_text": summary.summary_text,
            "main_concerns": summary.main_concerns,
            "recurring_emotions": summary.recurring_emotions,
            "important_triggers": summary.important_triggers,
            "reported_symptoms": summary.reported_symptoms,
            "session_changes": summary.session_changes,
            "coping_strategies": summary.coping_strategies,
            "updated_at": summary.updated_at.isoformat(),
        },
    }


@router.post("/{conversation_id}/messages")
async def send_message(
    conversation_id: uuid.UUID,
    body: SendMessageIn,
    request: Request,
    db: DB,
    user: ConsentedUser,
):
    conv = await _owned_conversation(db, user, conversation_id)
    return await process_turn(
        db,
        request.app.state.llm_gateway,
        user=user,
        conversation=conv,
        text=body.message.strip(),
        preferred_provider=body.provider,
        mood_score=body.mood_score,
        distress_score=body.distress_score,
    )


@router.post("/{conversation_id}/messages/stream")
async def stream_message(
    conversation_id: uuid.UUID,
    body: SendMessageIn,
    request: Request,
    db: DB,
    user: ConsentedUser,
):
    conv = await _owned_conversation(db, user, conversation_id)
    gen = stream_turn(
        db,
        request.app.state.llm_gateway,
        user=user,
        conversation=conv,
        text=body.message.strip(),
        preferred_provider=body.provider,
        mood_score=body.mood_score,
        distress_score=body.distress_score,
    )
    return StreamingResponse(gen, media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.delete("/{conversation_id}")
async def delete_conversation(conversation_id: uuid.UUID, user: CurrentUser, db: DB):
    conv = await _owned_conversation(db, user, conversation_id)
    await db.delete(conv)
    await db.commit()
    return {"deleted": True}
