"""Public read API. Event lists and show detail are cache-aside (X-Cache: HIT|MISS shows which)."""

import uuid
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Response

from app.api.deps import CacheDep, DbSession, SettingsDep
from app.schemas.catalog import EventDetail, EventFilters, EventPage, ShowDetail, VenueWithSeats
from app.services import catalog

router = APIRouter(tags=["catalog"])


def _json(payload: str, *, hit: bool) -> Response:
    # Cached payloads are already-serialised JSON: return them as-is instead of parsing and re-encoding.
    return Response(payload, media_type="application/json", headers={"X-Cache": "HIT" if hit else "MISS"})


@router.get("/events", response_model=EventPage)
async def list_events(
    filters: Annotated[EventFilters, Query()], db: DbSession, cache: CacheDep, settings: SettingsDep
) -> Response:
    """Upcoming events with at least one scheduled show matching the filters. Dates are local days."""
    params = filters.model_dump(mode="json")
    cached, key = await cache.get_event_list(params)
    if cached is not None:
        return _json(cached, hit=True)
    payload = (await catalog.list_events(db, filters, ZoneInfo(settings.timezone))).model_dump_json()
    if key is not None:
        await cache.set_event_list(key, payload)
    return _json(payload, hit=False)


@router.get("/events/{event_id}", response_model=EventDetail)
async def get_event(event_id: uuid.UUID, db: DbSession) -> EventDetail:
    return await catalog.get_event(db, event_id)


@router.get("/shows/{show_id}", response_model=ShowDetail)
async def get_show(show_id: uuid.UUID, db: DbSession, cache: CacheDep) -> Response:
    """A show with its seat map."""
    cached = await cache.get_show(show_id)
    if cached is not None:
        return _json(cached, hit=True)
    payload = (await catalog.get_show(db, show_id)).model_dump_json()
    await cache.set_show(show_id, payload)
    return _json(payload, hit=False)


@router.get("/venues", response_model=list[VenueWithSeats])
async def list_venues(db: DbSession) -> list[VenueWithSeats]:
    return await catalog.list_venues(db)
