"""Rate limiting: in memory for one process, or in the database when instances share it."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import math
import time
from collections import deque
from collections.abc import Callable
from typing import Protocol

from sqlalchemy import delete

from app.core.errors import GatewayRateLimited
from app.db.models import RateLimitWindow
from app.db.session import Database, upsert


class Limiter(Protocol):
    limit: int

    async def hit(self, client: str) -> int:
        """Record a request and return how many remain, or raise GatewayRateLimited."""


class SlidingWindowLimiter:
    """Allows a number of hits per client within a moving time window, in this process."""

    def __init__(
        self,
        limit: int,
        window_seconds: float = 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    async def hit(self, client: str) -> int:
        return self.check(client)

    def check(self, client: str) -> int:
        now = self._clock()
        hits = self._hits.setdefault(client, deque())
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            raise _limited(self.limit, hits[0] + self.window - now)
        hits.append(now)
        if len(self._hits) > 1000:
            self._forget_idle_clients(now)
        return self.limit - len(hits)

    def _forget_idle_clients(self, now: float) -> None:
        cutoff = now - self.window
        idle = [key for key, hits in self._hits.items() if not hits or hits[-1] <= cutoff]
        for key in idle:
            del self._hits[key]


class SharedLimiter:
    """Counts hits per calendar minute in the database.

    On Vercel each instance has its own memory, so counting there would let a client send
    the full allowance to every instance.
    """

    WINDOW = 60

    def __init__(
        self,
        db: Database,
        name: str,
        limit: int,
        secret: bytes,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.limit = limit
        self._db = db
        self._name = name
        self._secret = secret
        self._clock = clock

    async def hit(self, client: str) -> int:
        now = self._clock()
        window = int(now // self.WINDOW)
        ends = (window + 1) * self.WINDOW
        person = hmac.new(self._secret, client.encode(), hashlib.sha256).hexdigest()[:32]
        async with self._db.session() as session:
            insert = upsert(session, RateLimitWindow).values(
                bucket=f"{self._name}:{person}:{window}",
                hits=1,
                expires_at=dt.datetime.fromtimestamp(ends, dt.UTC),
            )
            hits = await session.scalar(
                insert.on_conflict_do_update(
                    index_elements=["bucket"], set_={"hits": RateLimitWindow.hits + 1}
                ).returning(RateLimitWindow.hits)
            )
            if hits == 1:
                moment = dt.datetime.fromtimestamp(now, dt.UTC)
                await session.execute(
                    delete(RateLimitWindow).where(RateLimitWindow.expires_at <= moment)
                )
        if hits > self.limit:
            raise _limited(self.limit, ends - now)
        return self.limit - hits


def _limited(limit: int, seconds: float) -> GatewayRateLimited:
    wait = max(1, math.ceil(seconds))
    return GatewayRateLimited(
        f"Too many requests. The limit is {limit} per minute.",
        hint=f"Try again in {wait} seconds.",
        retry_after=wait,
    )
