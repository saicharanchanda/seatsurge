"""Catalog queries and admin writes. No FastAPI imports: routers call these and handle caching."""

import uuid
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Event, Seat, Show, Venue
from app.schemas.catalog import (
    EventCreate,
    EventDetail,
    EventFilters,
    EventPage,
    EventRef,
    EventSummary,
    EventUpdate,
    SeatOut,
    ShowCreate,
    ShowDetail,
    ShowSummary,
    ShowUpdate,
    VenueCreate,
    VenueOut,
    VenueWithSeats,
)
from seatsurge_common.errors import AppError, ConflictError, NotFoundError

MAX_UPCOMING_SHOWS = 200


def _venue_out(v: Venue) -> VenueOut:
    return VenueOut(id=v.id, name=v.name, city=v.city, address=v.address)


# --- public reads ------------------------------------------------------------------


async def list_events(
    db: AsyncSession, f: EventFilters, tz: ZoneInfo, now: datetime | None = None
) -> EventPage:
    """Events that have at least one scheduled show matching the filters, soonest first."""
    now = now or datetime.now(UTC)
    lower = now
    if f.date_from:
        lower = max(now, datetime.combine(f.date_from, time.min, tz))
    conditions = [Show.status == "scheduled", Show.starts_at >= lower]
    if f.date_to:
        conditions.append(Show.starts_at < datetime.combine(f.date_to + timedelta(days=1), time.min, tz))

    matching_shows = select(Show.event_id, func.min(Show.starts_at).label("next_show_at")).where(*conditions)
    if f.city:
        matching_shows = matching_shows.join(Venue, Venue.id == Show.venue_id).where(
            func.lower(Venue.city) == f.city.lower()
        )
    shows_sq = matching_shows.group_by(Show.event_id).subquery()

    query = select(Event, shows_sq.c.next_show_at).join(shows_sq, shows_sq.c.event_id == Event.id)
    if f.category:
        query = query.where(Event.category == f.category)
    if f.language:
        query = query.where(func.lower(Event.language) == f.language.lower())

    total = await db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = (
        await db.execute(
            query.order_by(shows_sq.c.next_show_at, Event.id).limit(f.size).offset((f.page - 1) * f.size)
        )
    ).all()
    items = [
        EventSummary(
            id=e.id,
            title=e.title,
            category=e.category,
            language=e.language,
            duration_min=e.duration_min,
            next_show_at=next_show_at,
        )
        for e, next_show_at in rows
    ]
    return EventPage(items=items, page=f.page, size=f.size, total=total)


async def get_event(db: AsyncSession, event_id: uuid.UUID, now: datetime | None = None) -> EventDetail:
    event = await db.get(Event, event_id)
    if event is None:
        raise NotFoundError("Event not found")
    rows = (
        await db.execute(
            select(Show, Venue)
            .join(Venue, Venue.id == Show.venue_id)
            .where(
                Show.event_id == event_id,
                Show.status == "scheduled",
                Show.starts_at >= (now or datetime.now(UTC)),
            )
            .order_by(Show.starts_at)
            .limit(MAX_UPCOMING_SHOWS)
        )
    ).all()
    return EventDetail(
        id=event.id,
        title=event.title,
        category=event.category,
        description=event.description,
        language=event.language,
        duration_min=event.duration_min,
        upcoming_shows=[
            ShowSummary(
                id=s.id,
                starts_at=s.starts_at,
                status=s.status,
                price_by_category=s.price_by_category,
                venue=_venue_out(v),
            )
            for s, v in rows
        ],
    )


async def get_show(db: AsyncSession, show_id: uuid.UUID) -> ShowDetail:
    row = (
        await db.execute(
            select(Show, Event, Venue)
            .join(Event, Event.id == Show.event_id)
            .join(Venue, Venue.id == Show.venue_id)
            .where(Show.id == show_id)
        )
    ).first()
    if row is None:
        raise NotFoundError("Show not found")
    show, event, venue = row
    seats = (
        (
            await db.execute(
                select(Seat).where(Seat.venue_id == venue.id).order_by(Seat.section, Seat.row, Seat.number)
            )
        )
        .scalars()
        .all()
    )
    return ShowDetail(
        id=show.id,
        starts_at=show.starts_at,
        status=show.status,
        price_by_category=show.price_by_category,
        event=EventRef(
            id=event.id,
            title=event.title,
            category=event.category,
            language=event.language,
            duration_min=event.duration_min,
        ),
        venue=_venue_out(venue),
        seat_count=len(seats),
        seats=[
            SeatOut(id=s.id, section=s.section, row=s.row, number=s.number, category=s.category)
            for s in seats
        ],
    )


async def list_venues(db: AsyncSession) -> list[VenueWithSeats]:
    rows = (
        await db.execute(
            select(Venue, func.count(Seat.id), func.array_agg(func.distinct(Seat.category)))
            .outerjoin(Seat, Seat.venue_id == Venue.id)
            .group_by(Venue.id)
            .order_by(Venue.city, Venue.name)
        )
    ).all()
    return [
        VenueWithSeats(
            id=v.id,
            name=v.name,
            city=v.city,
            address=v.address,
            seat_count=count,
            categories=sorted(c for c in (cats or []) if c),
        )
        for v, count, cats in rows
    ]


# --- admin writes ------------------------------------------------------------------


async def create_venue(db: AsyncSession, body: VenueCreate) -> uuid.UUID:
    venue = Venue(name=body.name, city=body.city, address=body.address)
    db.add(venue)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ConflictError(
            "A venue with this name already exists in this city", code="venue_exists"
        ) from None
    seats = [
        {"venue_id": venue.id, "section": s.name, "row": row, "number": n, "category": s.category}
        for s in body.sections
        for row in s.rows
        for n in range(1, s.seats_per_row + 1)
    ]
    try:
        await db.execute(insert(Seat), seats)
    except IntegrityError:
        await db.rollback()
        raise AppError(
            "Seat layout contains duplicate rows", code="invalid_layout", status_code=422
        ) from None
    await db.commit()
    return venue.id


async def create_event(db: AsyncSession, body: EventCreate) -> uuid.UUID:
    event = Event(**body.model_dump())
    db.add(event)
    await db.commit()
    return event.id


async def update_event(db: AsyncSession, event_id: uuid.UUID, body: EventUpdate) -> list[uuid.UUID]:
    """Returns the ids of the event's shows, whose cached detail embeds event fields."""
    result = await db.execute(
        update(Event)
        .where(Event.id == event_id)
        .values(**body.model_dump(exclude_unset=True))
        .returning(Event.id)
    )
    if result.scalar_one_or_none() is None:
        await db.rollback()
        raise NotFoundError("Event not found")
    show_ids = list((await db.execute(select(Show.id).where(Show.event_id == event_id))).scalars())
    await db.commit()
    return show_ids


async def _venue_categories(db: AsyncSession, venue_id: uuid.UUID) -> set[str]:
    return set(
        (await db.execute(select(Seat.category).where(Seat.venue_id == venue_id).distinct())).scalars()
    )


def _check_prices(prices: dict[str, int], categories: set[str]) -> None:
    """Every seat category of the venue needs exactly one price, and nothing else may be priced."""
    if set(prices) != categories:
        missing, extra = sorted(categories - set(prices)), sorted(set(prices) - categories)
        raise AppError(
            f"Prices must cover exactly the venue's seat categories (missing: {missing or '-'}, "
            f"unknown: {extra or '-'})",
            code="invalid_prices",
            status_code=422,
        )


def _check_future(starts_at: datetime) -> None:
    if starts_at <= datetime.now(UTC):
        raise AppError("A show must start in the future", code="invalid_start", status_code=422)


async def create_show(db: AsyncSession, body: ShowCreate) -> uuid.UUID:
    if await db.get(Event, body.event_id) is None:
        raise NotFoundError("Event not found")
    if await db.get(Venue, body.venue_id) is None:
        raise NotFoundError("Venue not found")
    _check_future(body.starts_at)
    _check_prices(body.price_by_category, await _venue_categories(db, body.venue_id))
    show = Show(**body.model_dump())
    db.add(show)
    await db.commit()
    return show.id


async def update_show(db: AsyncSession, show_id: uuid.UUID, body: ShowUpdate) -> None:
    show = await db.get(Show, show_id)
    if show is None:
        raise NotFoundError("Show not found")
    values = body.model_dump(exclude_unset=True)
    if body.starts_at is not None:
        _check_future(body.starts_at)
    if body.price_by_category is not None:
        _check_prices(body.price_by_category, await _venue_categories(db, show.venue_id))
    await db.execute(update(Show).where(Show.id == show_id).values(**values))
    await db.commit()
