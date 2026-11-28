"""Request and response models for holds, bookings and availability."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

BookingStatus = Literal["PENDING_PAYMENT", "CONFIRMED", "FAILED", "EXPIRED"]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HoldCreate(_In):
    show_id: uuid.UUID
    # Upper bound enforced again against HOLD_MAX_SEATS in the service (env-configurable, <= 50).
    seat_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)

    @field_validator("seat_ids")
    @classmethod
    def _unique(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(value)) != len(value):
            raise ValueError("seat_ids must not contain duplicates")
        return value


class HoldOut(BaseModel):
    hold_id: str
    show_id: uuid.UUID
    seat_ids: list[uuid.UUID]
    expires_at: datetime


class BookingCreate(_In):
    hold_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class BookingSeatOut(BaseModel):
    seat_id: uuid.UUID
    category: str
    label: str
    price_paise: int


class TicketOut(BaseModel):
    code: str
    qr_payload: str
    issued_at: datetime


class BookingOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    show_id: uuid.UUID
    status: BookingStatus
    amount_paise: int
    seats: list[BookingSeatOut]
    ticket: TicketOut | None = None
    created_at: datetime
    updated_at: datetime


class BookingPage(BaseModel):
    items: list[BookingOut]
    page: int
    size: int
    total: int


class Availability(BaseModel):
    show_id: uuid.UUID
    booked: list[uuid.UUID]
    held: list[uuid.UUID]
