"""Fixed-window rate limits stored in Postgres (no Redis needed).

Each hit is an atomic upsert on (key, window_start), committed in its own short
transaction so that requests which fail later still count.
"""

import time
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Annotated, Protocol

from fastapi import Depends, Request
from sqlalchemy import DateTime, Integer, String, delete, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.core.config import get_settings, parse_rate
from app.core.db import Base, SessionLocal
from app.core.errors import TooManyRequests


class RateLimitCounter(Base):
    __tablename__ = "rate_limits"

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def _window_start(seconds: int, now: float) -> datetime:
    return datetime.fromtimestamp(now - (now % seconds), UTC)


async def increment(session: AsyncSession, key: str, seconds: int, now: float) -> int:
    """Add one hit to the key's current window and return the new count."""
    stmt = (
        insert(RateLimitCounter)
        .values(key=key, window_start=_window_start(seconds, now), count=1)
        .on_conflict_do_update(
            index_elements=["key", "window_start"],
            set_={"count": RateLimitCounter.count + 1},
        )
        .returning(RateLimitCounter.count)
    )
    return int((await session.execute(stmt)).scalar_one())


async def purge_old(session: AsyncSession, older_than: timedelta = timedelta(days=1)) -> None:
    await session.execute(
        delete(RateLimitCounter).where(
            RateLimitCounter.window_start < datetime.now(UTC) - older_than
        )
    )


class RateLimiter(Protocol):
    async def hit(self, key: str, spec: str) -> None:
        """Count a request against `key` with a '<count>/<seconds>' limit; raise when over."""
        ...


_MESSAGE = "Too many attempts. Please wait a while and try again."


class PostgresRateLimiter:
    async def hit(self, key: str, spec: str) -> None:
        limit, seconds = parse_rate(spec)
        async with SessionLocal() as session, session.begin():
            count = await increment(session, key, seconds, time.time())
        if count > limit:
            raise TooManyRequests(_MESSAGE, code="rate_limited")


class InMemoryRateLimiter:
    """For tests: same semantics, no database."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.counts: dict[tuple[str, int], int] = defaultdict(int)
        self._clock = clock

    async def hit(self, key: str, spec: str) -> None:
        limit, seconds = parse_rate(spec)
        window = int(self._clock() // seconds)
        self.counts[(key, window)] += 1
        if self.counts[(key, window)] > limit:
            raise TooManyRequests(_MESSAGE, code="rate_limited")


_postgres_limiter = PostgresRateLimiter()


def get_rate_limiter() -> RateLimiter:
    """FastAPI dependency (tests override it with InMemoryRateLimiter)."""
    return _postgres_limiter


Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]


def _ip(value: str) -> IPv4Address | IPv6Address | None:
    try:
        return ip_address(value.strip())
    except ValueError:
        return None


def _trusted(address: IPv4Address | IPv6Address | None) -> bool:
    if address is None:
        return False
    return any(address in network for network in get_settings().trusted_proxy_networks)


def client_ip(request: Request) -> str:
    """The client address for per-IP limits (SEC6C-M2).

    When the direct peer is a trusted proxy (``GD_TRUSTED_PROXIES``), the address is read from
    ``X-Forwarded-For``, right to left, skipping trusted proxies: the first address that isn't
    one is the client (proxies append, so the left part is whatever the client claimed). From
    any other peer the header is ignored, so it can't be spoofed. Uvicorn runs with
    ``--proxy-headers --forwarded-allow-ips`` set to the same list; when it has already
    replaced the peer with the client, that client isn't trusted and is returned as is. Uvicorn
    doesn't check that the entry is an address, so anything else counts as ``"unknown"``."""
    peer = request.client.host if request.client else "unknown"
    peer_address = _ip(peer)
    if peer_address is None:
        return "unknown"
    if not _trusted(peer_address):
        return str(peer_address)
    forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
    hops = [h for h in (part.strip() for part in forwarded.split(",")) if h]
    for hop in reversed(hops):
        address = _ip(hop)
        if address is None:
            return peer  # a malformed chain: fall back to the proxy itself
        if not _trusted(address):
            return str(address)
    return str(_ip(hops[0])) if hops else peer
