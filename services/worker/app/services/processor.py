"""Handle one booking.created event (ADR-0006 §2, §4). No FastAPI or aio-pika imports.

Idempotent: the booking's status is the guard. Payment runs outside any transaction; the result is applied
under ``SELECT … FOR UPDATE`` only if the booking is still PENDING_PAYMENT.
"""

from __future__ import annotations

import json
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import metrics
from app.services.payments import PaymentGateway
from app.tables import CONFIRMED, EXPIRED, FAILED, PENDING_PAYMENT, booking_seats, bookings, tickets

logger = logging.getLogger(__name__)

Outcome = Literal["confirmed", "failed", "duplicate"]

# No 0/O, 1/I/L: the code is read out at the venue gate.
TICKET_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
TICKET_CODE_LENGTH = 10


class PoisonMessageError(Exception):
    """Retrying can't fix this message (not JSON, missing fields, unknown booking): dead-letter it."""


@dataclass(frozen=True)
class BookingCreated:
    booking_id: uuid.UUID
    show_id: uuid.UUID

    @classmethod
    def parse(cls, body: bytes) -> BookingCreated:
        try:
            data = json.loads(body)
            return cls(booking_id=uuid.UUID(data["booking_id"]), show_id=uuid.UUID(data["show_id"]))
        except (ValueError, KeyError, TypeError) as exc:
            raise PoisonMessageError(f"malformed booking.created: {type(exc).__name__}") from exc


def new_ticket_code() -> str:
    return "".join(secrets.choice(TICKET_ALPHABET) for _ in range(TICKET_CODE_LENGTH))


def qr_payload(booking_id: uuid.UUID, code: str) -> str:
    return f"SEATSURGE:1:{booking_id}:{code}"


def availability_key(show_id: uuid.UUID) -> str:
    return f"avail:{show_id}"  # booking's availability cache (Redis db2)


async def release_seats(db: AsyncSession, booking_ids: list[uuid.UUID]) -> None:
    await db.execute(delete(booking_seats).where(booking_seats.c.booking_id.in_(booking_ids)))


async def invalidate_availability(redis: Redis | None, show_ids: set[uuid.UUID]) -> None:
    if redis is None or not show_ids:
        return
    try:
        await redis.delete(*(availability_key(s) for s in show_ids))
    except RedisError:
        logger.warning("availability_invalidate_failed")  # the 1 s TTL makes it right soon anyway


class BookingProcessor:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        gateway: PaymentGateway,
        redis: Redis | None,
    ) -> None:
        self.session_factory = session_factory
        self.gateway = gateway
        self.redis = redis

    async def handle(self, event: BookingCreated) -> Outcome:
        async with self.session_factory() as db:
            row = (
                await db.execute(
                    select(bookings.c.status, bookings.c.amount_paise, bookings.c.created_at).where(
                        bookings.c.id == event.booking_id
                    )
                )
            ).one_or_none()
        if row is None:
            raise PoisonMessageError("unknown booking")
        if row.status != PENDING_PAYMENT:
            return "duplicate"  # already processed (duplicate delivery) or expired

        result = await self.gateway.charge(event.booking_id, row.amount_paise)  # may raise: retried

        async with self.session_factory() as db, db.begin():
            status = await db.scalar(
                select(bookings.c.status).where(bookings.c.id == event.booking_id).with_for_update()
            )
            if status != PENDING_PAYMENT:
                return "duplicate"  # another replica or the sweeper got there first
            now = datetime.now(UTC)
            if result == "approved":
                code = new_ticket_code()
                await db.execute(
                    update(bookings)
                    .where(bookings.c.id == event.booking_id)
                    .values(status=CONFIRMED, updated_at=now)
                )
                await db.execute(
                    insert(tickets).values(
                        booking_id=event.booking_id,
                        code=code,
                        qr_payload=qr_payload(event.booking_id, code),
                        issued_at=now,
                    )
                )
                outcome: Outcome = "confirmed"
            else:
                await db.execute(
                    update(bookings)
                    .where(bookings.c.id == event.booking_id)
                    .values(status=FAILED, updated_at=now)
                )
                await release_seats(db, [event.booking_id])
                outcome = "failed"

        if outcome == "failed":
            await invalidate_availability(self.redis, {event.show_id})
            metrics.BOOKINGS_FAILED.inc()
        else:
            metrics.BOOKINGS_CONFIRMED.inc()
        metrics.PAYMENT_LAG_SECONDS.observe(max(0.0, (datetime.now(UTC) - row.created_at).total_seconds()))
        logger.info("booking_" + outcome, extra={"booking_id": str(event.booking_id)})
        return outcome


async def expire_stale(
    session_factory: async_sessionmaker[AsyncSession],
    redis: Redis | None,
    *,
    timeout_s: int,
    batch_size: int,
) -> int:
    """PENDING_PAYMENT older than timeout_s → EXPIRED, seats released. Safe to run on several replicas."""
    cutoff = datetime.fromtimestamp(datetime.now(UTC).timestamp() - timeout_s, UTC)
    async with session_factory() as db, db.begin():
        rows = (
            await db.execute(
                select(bookings.c.id, bookings.c.show_id)
                .where(bookings.c.status == PENDING_PAYMENT, bookings.c.created_at < cutoff)
                .order_by(bookings.c.created_at)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        ).all()
        if not rows:
            return 0
        ids = [r.id for r in rows]
        await db.execute(
            update(bookings)
            .where(bookings.c.id.in_(ids))
            .values(status=EXPIRED, updated_at=datetime.now(UTC))
        )
        await release_seats(db, ids)
    await invalidate_availability(redis, {r.show_id for r in rows})
    metrics.BOOKINGS_EXPIRED.inc(len(rows))
    logger.info("bookings_expired", extra={"count": len(rows)})
    return len(rows)
