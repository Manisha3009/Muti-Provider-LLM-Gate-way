"""Database engine and session factory, for SQLite and PostgreSQL."""

from __future__ import annotations

import ssl
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

import asyncpg
from sqlalchemy import CursorResult, Delete, event, make_url, text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.db.models import Base

# Any fixed number works, as long as every instance uses the same one.
_STARTUP_LOCK = 7_203_115
# asyncpg reports a failed connection with its own errors, and SQLAlchemy passes them on
# unchanged. The rest of the application expects a SQLAlchemyError.
_CONNECTION_ERRORS = (OSError, asyncpg.PostgresError, asyncpg.InterfaceError)


class Database:
    """Owns the engine and hands out short-lived sessions."""

    def __init__(self, url: str) -> None:
        if url.startswith("sqlite"):
            # hide_parameters keeps prompts and encrypted keys out of SQL error messages.
            self.engine: AsyncEngine = create_async_engine(url, hide_parameters=True)
            event.listen(self.engine.sync_engine, "connect", _configure_sqlite)
        else:
            self.engine = _create_postgres_engine(url)
        self._sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def create_tables(self) -> None:
        async with self.engine.begin() as connection:
            if self.engine.dialect.name == "postgresql":
                await connection.execute(_lock_statement())
            await connection.run_sync(Base.metadata.create_all)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Yield a session that commits on success and rolls back on any error."""
        async with self._sessions() as session:
            try:
                yield session
                await session.commit()
            except BaseException as exc:
                await session.rollback()
                if isinstance(exc, _CONNECTION_ERRORS):
                    raise OperationalError("connect", None, exc) from exc
                raise

    @asynccontextmanager
    async def startup_session(self) -> AsyncIterator[AsyncSession]:
        """A session that only one starting instance can hold at a time."""
        async with self.session() as session:
            if self.engine.dialect.name == "postgresql":
                await session.execute(_lock_statement())
            yield session

    async def close(self) -> None:
        await self.engine.dispose()


async def delete_rows(session: AsyncSession, statement: Delete) -> int:
    """Run a DELETE and return how many rows it removed."""
    return cast(CursorResult[Any], await session.execute(statement)).rowcount


def upsert(session: AsyncSession, table: type[Base]) -> Any:
    """An INSERT that supports ON CONFLICT, in the dialect of this session's database."""
    is_postgres = session.get_bind().dialect.name == "postgresql"
    return (postgresql if is_postgres else sqlite).insert(table)


def _lock_statement() -> Any:
    # Released automatically at the end of the transaction, even through a pooler.
    return text(f"SELECT pg_advisory_xact_lock({_STARTUP_LOCK})")


def _create_postgres_engine(address: str) -> AsyncEngine:
    """Connect with asyncpg, given a standard address as copied from a provider."""
    url = make_url(address)
    mode = str(url.query.get("sslmode", "prefer"))
    # Options such as channel_binding are for other drivers, and asyncpg refuses them.
    return create_async_engine(
        url.set(drivername="postgresql+asyncpg", query={}),
        hide_parameters=True,
        pool_size=5,
        max_overflow=5,
        # Hosted databases sleep and serverless functions pause, so check before each use.
        pool_pre_ping=True,
        pool_recycle=300,
        connect_args={
            "ssl": ssl.create_default_context() if mode.startswith("verify") else mode,
            "timeout": 20,
            # Poolers such as PgBouncer hand each transaction a different connection, so
            # prepared statements must not be reused or share a name.
            "statement_cache_size": 0,
            "prepared_statement_cache_size": 0,
            "prepared_statement_name_func": lambda: f"__gateway_{uuid.uuid4().hex}__",
        },
    )


def _configure_sqlite(connection: Any, _record: Any) -> None:
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.execute("PRAGMA busy_timeout = 5000")
    cursor.close()
