"""Admin write API: role=admin required (401 logged out, 403 users; CSRF on every write).

Each write invalidates exactly what it can change, after the DB commit:
  new event          → event lists (cheap; it has no shows yet, but keeps the rule simple)
  event edit         → event lists + detail of every show of that event (they embed the title etc.)
  new show           → event lists
  show edit / cancel → event lists + that show's detail
"""

import uuid

from fastapi import APIRouter, Depends, status

from app.api.deps import CacheDep, DbSession
from app.schemas.catalog import Created, EventCreate, EventUpdate, ShowCreate, ShowUpdate, VenueCreate
from app.services import catalog
from seatsurge_common.auth import require_role

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_role("admin"))])


@router.post("/venues", status_code=status.HTTP_201_CREATED, response_model=Created)
async def create_venue(body: VenueCreate, db: DbSession) -> Created:
    return Created(id=await catalog.create_venue(db, body))  # no cached read includes bare venues


@router.post("/events", status_code=status.HTTP_201_CREATED, response_model=Created)
async def create_event(body: EventCreate, db: DbSession, cache: CacheDep) -> Created:
    event_id = await catalog.create_event(db, body)
    await cache.invalidate_event_lists()
    return Created(id=event_id)


@router.patch("/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
async def update_event(event_id: uuid.UUID, body: EventUpdate, db: DbSession, cache: CacheDep) -> None:
    show_ids = await catalog.update_event(db, event_id, body)
    await cache.invalidate_event_lists()
    await cache.invalidate_shows(show_ids)


@router.post("/shows", status_code=status.HTTP_201_CREATED, response_model=Created)
async def create_show(body: ShowCreate, db: DbSession, cache: CacheDep) -> Created:
    show_id = await catalog.create_show(db, body)
    await cache.invalidate_event_lists()
    return Created(id=show_id)


@router.patch("/shows/{show_id}", status_code=status.HTTP_204_NO_CONTENT)
async def update_show(show_id: uuid.UUID, body: ShowUpdate, db: DbSession, cache: CacheDep) -> None:
    await catalog.update_show(db, show_id, body)
    await cache.invalidate_event_lists()
    await cache.invalidate_shows([show_id])
