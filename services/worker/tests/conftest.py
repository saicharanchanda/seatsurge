"""Fixtures for worker tests.

Integration tests run against the stack's isolated test resources (``make test-env``): database
``seatsurge_test`` (booking schema, migrated by services/booking), Redis DB 15 and RabbitMQ vhost
``seatsurge-test``. Bookings are inserted with SQL exactly as the booking service writes them.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aio_pika
import pytest
from aio_pika.abc import AbstractRobustConnection
from dotenv import dotenv_values
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.services.payments import PaymentGatewayError, PaymentResult
from app.settings import Settings
from seatsurge_common import messaging
from seatsurge_common.db import create_engine, create_session_factory
from seatsurge_common.redis import create_redis

REPO_ROOT = Path(__file__).resolve().parents[3]


def stack_settings(**overrides: Any) -> Settings:
    env = dotenv_values(REPO_ROOT / ".env")
    if not env:
        pytest.fail(f"{REPO_ROOT / '.env'} not found. Create it from .env.example and run `make up`.")
    base: dict[str, Any] = {
        "environment": "test",
        "log_level": "WARNING",
        "db_host": "127.0.0.1",  # not localhost: on Windows localhost tries IPv6 first
        "db_port": int(env.get("POSTGRES_HOST_PORT") or 5433),
        "db_name": "seatsurge_test",
        "db_user": "booking_svc",
        "db_password": env["BOOKING_DB_PASSWORD"],
        "redis_host": "127.0.0.1",
        "redis_port": int(env.get("REDIS_HOST_PORT") or 6380),
        "redis_password": env["REDIS_PASSWORD"],
        "hold_redis_db": 15,
        "rabbitmq_host": "127.0.0.1",
        "rabbitmq_port": int(env.get("RABBITMQ_HOST_PORT") or 5673),
        "rabbitmq_user": env["RABBITMQ_DEFAULT_USER"],
        "rabbitmq_password": env["RABBITMQ_DEFAULT_PASS"],
        "rabbitmq_vhost": "seatsurge-test",
    }
    return Settings(**(base | overrides))


class StubGateway:
    """Plays back a script of results; 'error' raises a transient gateway error."""

    def __init__(self, *script: str, delay_s: float = 0.0) -> None:
        self.script = list(script) or ["approved"]
        self.delay_s = delay_s
        self.calls: list[uuid.UUID] = []

    async def charge(self, booking_id: uuid.UUID, amount_paise: int) -> PaymentResult:
        self.calls.append(booking_id)
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        step = self.script[min(len(self.calls), len(self.script)) - 1]
        if step == "error":
            raise PaymentGatewayError("stub gateway error")
        return "approved" if step == "approved" else "declined"


class Db:
    def __init__(self, engine: AsyncEngine, factory: async_sessionmaker[AsyncSession]) -> None:
        self.engine = engine
        self.factory = factory

    async def sql(self, query: str, **params: Any) -> list[Any]:
        async with self.engine.begin() as conn:
            result = await conn.execute(text(query), params)
            return list(result.all()) if result.returns_rows else []

    async def booking(
        self, seats: int = 2, *, status: str = "PENDING_PAYMENT", age: timedelta = timedelta(0)
    ) -> tuple[uuid.UUID, uuid.UUID]:
        """Insert a booking like the booking service does. Returns (booking_id, show_id)."""
        booking_id, show_id = uuid.uuid4(), uuid.uuid4()
        created = datetime.now(UTC) - age
        await self.sql(
            "INSERT INTO bookings (id, user_id, show_id, status, amount_paise, idempotency_key, request_hash,"
            " created_at, updated_at) VALUES (:id, :user, :show, :status, :amount, :key, :hash, :at, :at)",
            id=booking_id,
            user=uuid.uuid4(),
            show=show_id,
            status=status,
            amount=50000 * seats,
            key=uuid.uuid4().hex,
            hash="0" * 64,
            at=created,
        )
        for n in range(seats):
            await self.sql(
                "INSERT INTO booking_seats (booking_id, seat_id, show_id, category, label, price_paise)"
                " VALUES (:b, :seat, :show, 'GOLD', :label, 50000)",
                b=booking_id,
                seat=uuid.uuid4(),
                show=show_id,
                label=f"A{n + 1}",
            )
        return booking_id, show_id

    async def status(self, booking_id: uuid.UUID) -> str:
        return str((await self.sql("SELECT status FROM bookings WHERE id = :id", id=booking_id))[0][0])

    async def seat_count(self, booking_id: uuid.UUID) -> int:
        return int(
            (await self.sql("SELECT count(*) FROM booking_seats WHERE booking_id = :id", id=booking_id))[0][0]
        )


@pytest.fixture
async def settings() -> Settings:
    return stack_settings()


@pytest.fixture
async def db(settings: Settings) -> AsyncIterator[Db]:
    engine = create_engine(settings)
    try:
        yield Db(engine, create_session_factory(engine))
    finally:
        await engine.dispose()


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    client = create_redis(settings, db=settings.hold_redis_db)
    try:
        await client.flushdb()
        yield client
    finally:
        await client.aclose()


@pytest.fixture
async def rabbit(settings: Settings) -> AsyncIterator[AbstractRobustConnection]:
    connection = await messaging.connect(settings, "worker-tests")
    async with connection:
        channel = await connection.channel()
        await messaging.declare_topology(channel)
        for name in (
            messaging.WORKER_QUEUE,
            messaging.WORKER_DLQ,
            *(messaging.retry_queue(d) for d in messaging.RETRY_DELAYS_MS),
        ):
            await (await channel.get_queue(name)).purge()
        yield connection


async def publish(connection: AbstractRobustConnection, body: bytes | dict[str, Any]) -> None:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    channel = await connection.channel()
    exchange = await channel.get_exchange(messaging.EVENTS_EXCHANGE)
    await exchange.publish(
        aio_pika.Message(raw, content_type="application/json", message_id=uuid.uuid4().hex),
        routing_key=messaging.BOOKING_CREATED,
    )
    await channel.close()


def event(booking_id: uuid.UUID, show_id: uuid.UUID) -> dict[str, str]:
    return {"type": "booking.created", "booking_id": str(booking_id), "show_id": str(show_id)}


async def eventually(check: Callable[[], Awaitable[bool]], timeout_s: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while not await check():
        if asyncio.get_running_loop().time() > deadline:
            pytest.fail("condition not met in time")
        await asyncio.sleep(0.05)
