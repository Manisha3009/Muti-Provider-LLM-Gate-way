"""Saved conversations."""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import NotFound
from app.db.models import ChatMessage, ChatSession, utc_now
from app.db.session import Database, delete_rows
from app.schemas.chat import SessionDetail, SessionSummary

TITLE_LENGTH = 60


class SessionService:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def list(self, limit: int) -> list[SessionSummary]:
        query = select(ChatSession).order_by(ChatSession.updated_at.desc()).limit(limit)
        async with self._db.session() as session:
            return [SessionSummary.model_validate(row) for row in await session.scalars(query)]

    async def get(self, session_id: str) -> SessionDetail:
        async with self._db.session() as session:
            return SessionDetail.model_validate(await get_chat_session(session, session_id))

    async def rename(self, session_id: str, title: str) -> SessionSummary:
        async with self._db.session() as session:
            chat = await get_chat_session(session, session_id)
            chat.title = title
            return SessionSummary.model_validate(chat)

    async def clear_messages(self, session_id: str) -> int:
        """Empty a conversation but keep it, with its title and model."""
        async with self._db.session() as session:
            await get_chat_session(session, session_id)
            return await delete_rows(
                session, delete(ChatMessage).where(ChatMessage.session_id == session_id)
            )

    async def delete(self, session_id: str) -> None:
        async with self._db.session() as session:
            await session.delete(await get_chat_session(session, session_id))

    async def delete_all(self) -> int:
        async with self._db.session() as session:
            return await delete_rows(session, delete(ChatSession))


async def get_chat_session(session: AsyncSession, session_id: str) -> ChatSession:
    query = (
        select(ChatSession)
        .options(selectinload(ChatSession.messages))
        .where(ChatSession.id == session_id)
    )
    chat = await session.scalar(query)
    if chat is None:
        raise NotFound("That conversation no longer exists.", hint="Start a new chat.")
    return chat


async def save_exchange(
    session: AsyncSession,
    *,
    session_id: str | None,
    prompt: str,
    system_prompt: str | None,
    reply: ChatMessage,
) -> str:
    """Store a prompt and its answer, creating the conversation on the first exchange."""
    chat = await session.get(ChatSession, session_id) if session_id else None
    if chat is None:
        chat = ChatSession(title=_title_from(prompt))
        session.add(chat)
    chat.provider_slug = reply.provider_slug or ""
    chat.model_id = reply.model_id or ""
    chat.system_prompt = system_prompt or None
    chat.updated_at = utc_now()
    await session.flush()
    session.add(ChatMessage(session_id=chat.id, role="user", content=prompt))
    await session.flush()
    reply.session_id = chat.id
    session.add(reply)
    return chat.id


def _title_from(prompt: str) -> str:
    title = " ".join(prompt.split())
    return title if len(title) <= TITLE_LENGTH else f"{title[: TITLE_LENGTH - 1].rstrip()}…"
