"""Booking business logic: holds, confirmation, availability, listing (ADR-0005). No FastAPI imports."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app import metrics
from app.models import PENDING_PAYMENT, Booking, BookingSeat, OutboxEvent
from app.schemas.booking import Availability, BookingCreate, HoldCreate
from app.services.catalog_client import CatalogClient, ShowInfo
from app.services.holds import Hold, HoldStore
from seatsurge_common.errors import AppError, ConflictError, ErrorDetail, NotFoundError
from seatsurge_common.messaging import BOOKING_CREATED
from seatsurge_common.telemetry import current_trace_headers

logger = logging.getLogger(__name__)

IDEMPOTENCY_CONSTRAINT = "uq_bookings_user_id_idempotency_key"
SEAT_CONSTRAINT = "uq_booking_seats_show_id_seat_id"


def _seat_details(seat_ids: list[uuid.UUID] | tuple[uuid.UUID, ...]) -> list[ErrorDetail]:
    return [ErrorDetail(field="seat_ids", message=str(s)) for s in seat_ids]


def _ensure_on_sale(show: ShowInfo) -> None:
    if not show.on_sale(datetime.now(UTC)):
        raise AppError("This show is not on sale", code="show_not_on_sale", status_code=409)


async def release_connection(db: AsyncSession) -> None:
    """End the current read-only transaction so its pooled connection goes back to the pool now.

    The request-scoped session would otherwise keep the connection (idle in transaction) until the
    response is sent, including while we wait on Redis or the catalog. In the first flash-sale run that
    exhausted the pool (10 + 5) at ~140 req/s and turned waits into 500s.
    """
    await db.rollback()


async def booked_seat_ids(
    db: AsyncSession, show_id: uuid.UUID, among: list[uuid.UUID] | None = None
) -> list[uuid.UUID]:
    query = select(BookingSeat.seat_id).where(BookingSeat.show_id == show_id)
    if among is not None:
        query = query.where(BookingSeat.seat_id.in_(among))
    return list((await db.scalars(query)).all())


# --- availability cache -----------------------------------------------------------------


class AvailabilityCache:
    """Short-TTL cache of the availability payload (Redis db2), invalidated on every change."""

    def __init__(self, redis: Redis, ttl_ms: int) -> None:
        self.redis = redis
        self.ttl_ms = ttl_ms

    @staticmethod
    def key(show_id: uuid.UUID) -> str:
        return f"avail:{show_id}"

    async def get(self, show_id: uuid.UUID) -> str | None:
        if self.ttl_ms == 0:
            return None
        try:
            raw = await self.redis.get(self.key(show_id))
        except RedisError:
            return None
        return None if raw is None else str(raw)

    async def set(self, show_id: uuid.UUID, payload: str) -> None:
        if self.ttl_ms == 0:
            return
        try:
            await self.redis.set(self.key(show_id), payload, px=self.ttl_ms)
        except RedisError:
            logger.warning("availability_cache_set_failed")

    async def invalidate(self, show_id: uuid.UUID) -> None:
        try:
            await self.redis.delete(self.key(show_id))
        except RedisError:
            logger.warning("availability_cache_invalidate_failed")


async def availability(
    db: AsyncSession, holds: HoldStore, cache: AvailabilityCache, show_id: uuid.UUID
) -> tuple[str, bool]:
    """(JSON payload, cache hit?) of booked + held seat ids for a show."""
    cached = await cache.get(show_id)
    if cached is not None:
        return cached, True
    booked = await booked_seat_ids(db, show_id)
    await release_connection(db)
    booked_set = set(booked)
    held = [s for s in await holds.held_seats(show_id) if s not in booked_set]
    payload = Availability(show_id=show_id, booked=sorted(booked), held=sorted(held)).model_dump_json()
    await cache.set(show_id, payload)
    return payload, False


@dataclass(frozen=True)
class Stores:
    """The non-DB collaborators of the booking flow (one set per app, built at start-up)."""

    holds: HoldStore
    catalog: CatalogClient
    cache: AvailabilityCache


# --- holds ----------------------------------------------------------------------------


async def create_hold(
    db: AsyncSession,
    stores: Stores,
    *,
    user_id: uuid.UUID,
    body: HoldCreate,
    max_seats: int,
) -> Hold:
    if len(body.seat_ids) > max_seats:
        raise AppError(f"At most {max_seats} seats per hold", code="too_many_seats", status_code=422)
    show = await stores.catalog.get_show(body.show_id)
    _ensure_on_sale(show)
    unknown = [s for s in body.seat_ids if s not in show.seats]
    if unknown:
        raise AppError(
            "Some seats are not part of this show's venue",
            code="unknown_seats",
            status_code=422,
            details=_seat_details(unknown),
        )

    result = await stores.holds.acquire(user_id, body.show_id, body.seat_ids)
    if result.existing_hold_id is not None:
        metrics.HOLD_REQUESTS.labels("user_has_hold").inc()
        raise ConflictError(
            "You already hold seats for this show: confirm or release that hold first",
            code="hold_exists",
            details=[ErrorDetail(field="hold_id", message=result.existing_hold_id)],
        )
    if result.hold is None:
        metrics.HOLD_REQUESTS.labels("conflict").inc()
        metrics.SEAT_HOLD_CONFLICTS.inc()
        raise ConflictError(
            "Some seats are no longer available",
            code="seats_unavailable",
            details=_seat_details(result.taken),
        )

    # Locks first, then the DB check: a seat confirmed by someone else has its lock released only
    # after the commit, so once we hold the lock its sale (if any) is visible here.
    sold = await booked_seat_ids(db, body.show_id, body.seat_ids)
    await release_connection(db)
    if sold:
        await stores.holds.release(result.hold)
        metrics.HOLD_REQUESTS.labels("already_booked").inc()
        metrics.SEAT_HOLD_CONFLICTS.inc()
        raise ConflictError(
            "Some seats are no longer available", code="seats_unavailable", details=_seat_details(sold)
        )

    metrics.HOLD_REQUESTS.labels("created").inc()
    await stores.cache.invalidate(body.show_id)
    return result.hold


async def get_own_hold(holds: HoldStore, hold_id: str, user_id: uuid.UUID) -> Hold:
    hold = await holds.get(hold_id)
    if hold is None or hold.user_id != user_id:  # someone else's hold looks exactly like a missing one
        raise NotFoundError("Hold not found or expired")
    return hold


async def release_hold(holds: HoldStore, cache: AvailabilityCache, hold_id: str, user_id: uuid.UUID) -> None:
    hold = await get_own_hold(holds, hold_id, user_id)
    await holds.release(hold)
    metrics.HOLDS_RELEASED.inc()
    await cache.invalidate(hold.show_id)


# --- confirmation -----------------------------------------------------------------------


def request_hash(body: BookingCreate) -> str:
    canonical = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


async def _by_idempotency_key(db: AsyncSession, user_id: uuid.UUID, key: str) -> Booking | None:
    query = (
        select(Booking)
        .where(Booking.user_id == user_id, Booking.idempotency_key == key)
        .options(selectinload(Booking.seats), selectinload(Booking.ticket))
    )
    return (await db.scalars(query)).one_or_none()


def _replay(existing: Booking, body_hash: str) -> Booking:
    if existing.request_hash != body_hash:
        metrics.BOOKING_REJECTIONS.labels("idempotency_key_reused").inc()
        raise ConflictError(
            "This Idempotency-Key was already used with a different request",
            code="idempotency_key_reused",
        )
    metrics.IDEMPOTENT_REPLAYS.inc()
    return existing


def _hold_expired() -> AppError:
    metrics.BOOKING_REJECTIONS.labels("hold_expired").inc()
    return AppError("Hold not found or expired", code="hold_expired", status_code=409)


def event_payload(booking: Booking) -> dict[str, Any]:
    return {
        "v": 1,
        "event_id": str(uuid.uuid4()),
        "type": BOOKING_CREATED,
        "occurred_at": datetime.now(UTC).isoformat(),
        "booking_id": str(booking.id),
        "user_id": str(booking.user_id),
        "show_id": str(booking.show_id),
        "amount_paise": booking.amount_paise,
        "seat_ids": [str(s.seat_id) for s in booking.seats],
    }


async def confirm(
    db: AsyncSession,
    stores: Stores,
    *,
    user_id: uuid.UUID,
    body: BookingCreate,
    idempotency_key: str,
) -> tuple[Booking, bool]:
    """Turn a hold into a PENDING_PAYMENT booking. Returns (booking, created); created=False on a replay."""
    body_hash = request_hash(body)
    existing = await _by_idempotency_key(db, user_id, idempotency_key)
    if existing is not None:
        return _replay(existing, body_hash), False
    # Nothing to replay: give the connection back before the Redis checks and the catalog call (both can
    # be slow under load); the write below takes a fresh one only for the transaction itself.
    await release_connection(db)

    hold = await stores.holds.get(body.hold_id)
    if hold is None or hold.user_id != user_id or not await stores.holds.owns_all_seats(hold):
        raise _hold_expired()
    show = await stores.catalog.get_show(hold.show_id, fresh=True)
    try:
        _ensure_on_sale(show)
    except AppError:
        metrics.BOOKING_REJECTIONS.labels("not_on_sale").inc()
        raise

    seats = []
    for seat_id in hold.seat_ids:
        info = show.seats.get(seat_id)
        if info is None or info.category not in show.price_by_category:
            raise AppError(
                "The venue's seat map changed, hold again", code="seat_map_changed", status_code=409
            )
        seats.append(
            BookingSeat(
                seat_id=seat_id,
                show_id=hold.show_id,
                category=info.category,
                label=info.label,
                price_paise=show.price_by_category[info.category],
            )
        )
    booking = Booking(
        id=uuid.uuid4(),
        user_id=user_id,
        show_id=hold.show_id,
        status=PENDING_PAYMENT,
        amount_paise=sum(s.price_paise for s in seats),
        idempotency_key=idempotency_key,
        request_hash=body_hash,
        seats=seats,
    )
    db.add(booking)
    db.add(
        OutboxEvent(
            aggregate_id=booking.id,
            type=BOOKING_CREATED,
            payload=event_payload(booking),
            # The confirm request's trace context: the relay and the worker continue this trace.
            headers=current_trace_headers(),
        )
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        message = str(exc.orig)
        if IDEMPOTENCY_CONSTRAINT in message:  # a concurrent request with the same key won the race
            winner = await _by_idempotency_key(db, user_id, idempotency_key)
            if winner is not None:
                return _replay(winner, body_hash), False
        if SEAT_CONSTRAINT in message:  # Redis was bypassed or lost a lock: Postgres still says no
            metrics.BOOKING_REJECTIONS.labels("seats_unavailable").inc()
            logger.warning("seat_constraint_violation", extra={"show_id": str(hold.show_id)})
            raise ConflictError("Some seats are no longer available", code="seats_unavailable") from exc
        raise

    metrics.BOOKINGS_CREATED.inc()
    await stores.holds.release_quietly(hold)
    await stores.cache.invalidate(hold.show_id)
    logger.info("booking_created", extra={"booking_id": str(booking.id), "seats": len(seats)})
    return booking, True


# --- reads -------------------------------------------------------------------------------


async def get_booking(
    db: AsyncSession, booking_id: uuid.UUID, user_id: uuid.UUID, *, is_admin: bool
) -> Booking:
    booking = (
        await db.scalars(
            select(Booking)
            .where(Booking.id == booking_id)
            .options(selectinload(Booking.seats), selectinload(Booking.ticket))
        )
    ).one_or_none()
    if booking is None or (booking.user_id != user_id and not is_admin):
        raise NotFoundError("Booking not found")
    return booking


async def list_bookings(
    db: AsyncSession,
    *,
    page: int,
    size: int,
    user_id: uuid.UUID | None,
    show_id: uuid.UUID | None = None,
) -> tuple[list[Booking], int]:
    """Newest first. user_id=None lists everyone's (admin)."""
    query = select(Booking)
    if user_id is not None:
        query = query.where(Booking.user_id == user_id)
    if show_id is not None:
        query = query.where(Booking.show_id == show_id)
    total = await db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = await db.scalars(
        query.options(selectinload(Booking.seats), selectinload(Booking.ticket))
        .order_by(Booking.created_at.desc(), Booking.id)
        .offset((page - 1) * size)
        .limit(size)
    )
    return list(rows.all()), total
