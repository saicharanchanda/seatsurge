"""Request/response bodies for the catalog. Money is integer paise everywhere, never floats."""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

EventCategory = Literal["movie", "comedy", "concert", "sports"]
ShowStatus = Literal["scheduled", "cancelled"]
SeatCategory = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,29}$")]
Paise = Annotated[int, Field(ge=0, le=10_000_000)]  # up to ₹1,00,000 per seat
Prices = Annotated[dict[SeatCategory, Paise], Field(min_length=1, max_length=10)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- public reads ------------------------------------------------------------------


class EventFilters(_In):
    city: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None
    category: EventCategory | None = None
    language: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)] | None = (
        None
    )
    date_from: date | None = None
    date_to: date | None = None
    page: int = Field(default=1, ge=1, le=1000)
    size: int = Field(default=20, ge=1, le=50)

    @model_validator(mode="after")
    def dates_in_order(self) -> Self:
        if self.date_from and self.date_to:
            if self.date_to < self.date_from:
                raise ValueError("date_to must not be before date_from")
            if (self.date_to - self.date_from).days > 90:
                raise ValueError("date range is limited to 90 days")
        return self


class EventSummary(BaseModel):
    id: uuid.UUID
    title: str
    category: EventCategory
    language: str
    duration_min: int
    next_show_at: datetime  # earliest matching scheduled show


class EventPage(BaseModel):
    items: list[EventSummary]
    page: int
    size: int
    total: int


class VenueOut(BaseModel):
    id: uuid.UUID
    name: str
    city: str
    address: str


class VenueWithSeats(VenueOut):
    seat_count: int
    categories: list[str]


class ShowSummary(BaseModel):
    id: uuid.UUID
    starts_at: datetime
    status: ShowStatus
    price_by_category: dict[str, int]
    venue: VenueOut


class EventDetail(BaseModel):
    id: uuid.UUID
    title: str
    category: EventCategory
    description: str
    language: str
    duration_min: int
    upcoming_shows: list[ShowSummary]


class SeatOut(BaseModel):
    id: uuid.UUID
    section: str
    row: str
    number: int
    category: str


class EventRef(BaseModel):
    id: uuid.UUID
    title: str
    category: EventCategory
    language: str
    duration_min: int


class ShowDetail(BaseModel):
    """A show with its full seat map. Availability (held/booked seats) comes from booking (Phase 3)."""

    id: uuid.UUID
    starts_at: datetime
    status: ShowStatus
    price_by_category: dict[str, int]
    event: EventRef
    venue: VenueOut
    seat_count: int
    seats: list[SeatOut]


# --- admin writes ------------------------------------------------------------------


class SectionLayout(_In):
    """A block of seats: every row in ``rows`` gets seats numbered 1..seats_per_row."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    category: SeatCategory
    rows: Annotated[
        list[Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{1,3}$")]],
        Field(min_length=1, max_length=40),
    ]
    seats_per_row: int = Field(ge=1, le=60)


class VenueCreate(_In):
    name: ShortText
    city: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    address: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    sections: Annotated[list[SectionLayout], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def layout_is_sane(self) -> Self:
        names = [s.name for s in self.sections]
        if len(set(names)) != len(names):
            raise ValueError("section names must be unique")
        if sum(len(s.rows) * s.seats_per_row for s in self.sections) > 5000:
            raise ValueError("a venue can have at most 5000 seats")
        return self


class EventCreate(_In):
    title: ShortText
    category: EventCategory
    description: Annotated[str, StringConstraints(max_length=4000)] = ""
    language: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
    duration_min: int = Field(ge=1, le=1440)


class EventUpdate(_In):
    title: ShortText | None = None
    category: EventCategory | None = None
    description: Annotated[str, StringConstraints(max_length=4000)] | None = None
    language: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)] | None = (
        None
    )
    duration_min: int | None = Field(default=None, ge=1, le=1440)

    @model_validator(mode="after")
    def not_empty(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("provide at least one field to update")
        return self


class ShowCreate(_In):
    event_id: uuid.UUID
    venue_id: uuid.UUID
    starts_at: AwareDatetime
    price_by_category: Prices


class ShowUpdate(_In):
    starts_at: AwareDatetime | None = None
    price_by_category: Prices | None = None
    status: ShowStatus | None = None

    @model_validator(mode="after")
    def not_empty(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("provide at least one field to update")
        return self


class Created(BaseModel):
    id: uuid.UUID
