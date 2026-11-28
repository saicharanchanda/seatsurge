"""Holds, bookings and availability. Every write needs a session + CSRF token (libs/common)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy import inspect

from app.api.deps import AvailabilityCacheDep, DbSession, HoldsDep, SettingsDep, StoresDep
from app.models import Booking
from app.schemas.booking import (
    Availability,
    BookingCreate,
    BookingOut,
    BookingPage,
    BookingSeatOut,
    HoldCreate,
    HoldOut,
    TicketOut,
)
from app.services import bookings
from app.services.holds import Hold
from seatsurge_common.auth import CurrentSession, require_role

router = APIRouter(tags=["booking"])
admin_router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_role("admin"))])

IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="Client-generated key; retrying with the same key and body returns the same booking",
    ),
]


def hold_out(hold: Hold) -> HoldOut:
    return HoldOut(
        hold_id=hold.hold_id, show_id=hold.show_id, seat_ids=list(hold.seat_ids), expires_at=hold.expires_at
    )


def _ticket_out(booking: Booking) -> TicketOut | None:
    # A booking created in this request has no ticket yet and the relationship was never loaded.
    if "ticket" in inspect(booking).unloaded or booking.ticket is None:
        return None
    t = booking.ticket
    return TicketOut(code=t.code, qr_payload=t.qr_payload, issued_at=t.issued_at)


def booking_out(booking: Booking) -> BookingOut:
    return BookingOut(
        id=booking.id,
        user_id=booking.user_id,
        show_id=booking.show_id,
        status=booking.status,
        amount_paise=booking.amount_paise,
        seats=[
            BookingSeatOut(seat_id=s.seat_id, category=s.category, label=s.label, price_paise=s.price_paise)
            for s in booking.seats
        ],
        ticket=_ticket_out(booking),
        created_at=booking.created_at,
        updated_at=booking.updated_at,
    )


@router.post("/holds", status_code=status.HTTP_201_CREATED, response_model=HoldOut)
async def create_hold(
    body: HoldCreate,
    session: CurrentSession,
    db: DbSession,
    stores: StoresDep,
    settings: SettingsDep,
) -> HoldOut:
    """Hold up to HOLD_MAX_SEATS seats for HOLD_TTL_S seconds: all or none (409 lists the taken ones)."""
    hold = await bookings.create_hold(
        db, stores, user_id=session.user_id, body=body, max_seats=settings.hold_max_seats
    )
    return hold_out(hold)


@router.get("/holds/{hold_id}", response_model=HoldOut)
async def get_hold(hold_id: str, session: CurrentSession, holds: HoldsDep) -> HoldOut:
    return hold_out(await bookings.get_own_hold(holds, hold_id, session.user_id))


@router.delete("/holds/{hold_id}", status_code=status.HTTP_204_NO_CONTENT)
async def release_hold(
    hold_id: str, session: CurrentSession, holds: HoldsDep, cache: AvailabilityCacheDep
) -> Response:
    await bookings.release_hold(holds, cache, hold_id, session.user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/bookings", status_code=status.HTTP_201_CREATED, response_model=BookingOut)
async def create_booking(
    body: BookingCreate,
    idempotency_key: IdempotencyKey,
    response: Response,
    session: CurrentSession,
    db: DbSession,
    stores: StoresDep,
) -> BookingOut:
    """Confirm a hold: one transaction writes the booking (PENDING_PAYMENT), its seats and an outbox row."""
    booking, created = await bookings.confirm(
        db,
        stores,
        user_id=session.user_id,
        body=body,
        idempotency_key=idempotency_key,
    )
    if not created:
        response.headers["Idempotent-Replayed"] = "true"
    return booking_out(booking)


@router.get("/bookings", response_model=BookingPage)
async def my_bookings(
    session: CurrentSession,
    db: DbSession,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> BookingPage:
    items, total = await bookings.list_bookings(db, page=page, size=size, user_id=session.user_id)
    return BookingPage(items=[booking_out(b) for b in items], page=page, size=size, total=total)


@router.get("/bookings/{booking_id}", response_model=BookingOut)
async def get_booking(booking_id: uuid.UUID, session: CurrentSession, db: DbSession) -> BookingOut:
    """Owner only (admins see every booking). Anyone else gets 404, not 403: ids are not confirmed."""
    booking = await bookings.get_booking(db, booking_id, session.user_id, is_admin=session.role == "admin")
    return booking_out(booking)


@router.get("/shows/{show_id}/availability", response_model=Availability)
async def show_availability(
    show_id: uuid.UUID, db: DbSession, holds: HoldsDep, cache: AvailabilityCacheDep
) -> Response:
    """Booked (DB) and held (Redis) seat ids. Public; cached for AVAILABILITY_CACHE_TTL_MS."""
    payload, hit = await bookings.availability(db, holds, cache, show_id)
    return Response(payload, media_type="application/json", headers={"X-Cache": "HIT" if hit else "MISS"})


@admin_router.get("/bookings", response_model=BookingPage)
async def all_bookings(
    db: DbSession,
    show_id: uuid.UUID | None = None,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> BookingPage:
    items, total = await bookings.list_bookings(db, page=page, size=size, user_id=None, show_id=show_id)
    return BookingPage(items=[booking_out(b) for b in items], page=page, size=size, total=total)
