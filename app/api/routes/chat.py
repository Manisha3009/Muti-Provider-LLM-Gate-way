"""The unified chat endpoint and saved conversations."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import ServicesDep, limit_chat
from app.schemas.chat import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    SessionDetail,
    SessionRename,
    SessionSummary,
)
from app.schemas.settings import DeletedCount

router = APIRouter()


@router.post("/chat/completions", dependencies=[Depends(limit_chat)], tags=["Chat"])
async def create_chat_completion(
    body: ChatCompletionRequest, request: Request, services: ServicesDep
) -> ChatCompletionResponse:
    """Send a prompt to any provider and get the answer in one consistent format."""
    return await services.gateway.complete(body, request.state.request_id)


@router.get("/sessions", tags=["Conversations"])
async def list_sessions(
    services: ServicesDep, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> list[SessionSummary]:
    return await services.sessions.list(limit)


@router.delete("/sessions", tags=["Conversations"])
async def delete_all_sessions(services: ServicesDep) -> DeletedCount:
    return DeletedCount(deleted=await services.sessions.delete_all())


@router.get("/sessions/{session_id}", tags=["Conversations"])
async def get_session(session_id: str, services: ServicesDep) -> SessionDetail:
    return await services.sessions.get(session_id)


@router.patch("/sessions/{session_id}", tags=["Conversations"])
async def rename_session(
    session_id: str, body: SessionRename, services: ServicesDep
) -> SessionSummary:
    return await services.sessions.rename(session_id, body.title)


@router.delete("/sessions/{session_id}", status_code=204, tags=["Conversations"])
async def delete_session(session_id: str, services: ServicesDep) -> None:
    await services.sessions.delete(session_id)


@router.delete("/sessions/{session_id}/messages", tags=["Conversations"])
async def clear_session(session_id: str, services: ServicesDep) -> DeletedCount:
    return DeletedCount(deleted=await services.sessions.clear_messages(session_id))
