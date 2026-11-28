"""Reads shows from the catalog service over its internal URL (ADR-0005 §2). No FastAPI imports.

Booking never reads catalog tables directly (schema per service, ADR-0002). Holds may use a show read
a few seconds old (per-process cache); confirmations ask for a fresh read so the price snapshot is current.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime

import httpx
from pydantic import BaseModel, ValidationError

from seatsurge_common.errors import AppError, NotFoundError

logger = logging.getLogger(__name__)

_MAX_CACHED_SHOWS = 2048


class CatalogUnavailableError(AppError):
    status_code = 503
    code = "catalog_unavailable"


class _Seat(BaseModel):
    id: uuid.UUID
    section: str
    row: str
    number: int
    category: str


class _Venue(BaseModel):
    id: uuid.UUID


class _Show(BaseModel):
    id: uuid.UUID
    starts_at: datetime
    status: str
    price_by_category: dict[str, int]
    venue: _Venue
    seats: list[_Seat]


@dataclass(frozen=True)
class SeatInfo:
    category: str
    label: str


@dataclass(frozen=True)
class ShowInfo:
    id: uuid.UUID
    starts_at: datetime
    status: str
    venue_id: uuid.UUID
    price_by_category: dict[str, int]
    seats: dict[uuid.UUID, SeatInfo]

    def on_sale(self, now: datetime) -> bool:
        return self.status == "scheduled" and self.starts_at > now

    @classmethod
    def from_catalog(cls, raw: _Show) -> ShowInfo:
        return cls(
            id=raw.id,
            starts_at=raw.starts_at,
            status=raw.status,
            venue_id=raw.venue.id,
            price_by_category=raw.price_by_category,
            seats={s.id: SeatInfo(s.category, f"{s.section} · {s.row}{s.number}") for s in raw.seats},
        )


class CatalogClient:
    def __init__(self, http: httpx.AsyncClient, cache_s: float) -> None:
        self.http = http
        self.cache_s = cache_s
        self._cache: dict[uuid.UUID, tuple[float, ShowInfo]] = {}

    async def get_show(self, show_id: uuid.UUID, *, fresh: bool = False) -> ShowInfo:
        if not fresh and self.cache_s > 0:
            hit = self._cache.get(show_id)
            if hit is not None and hit[0] > time.monotonic():
                return hit[1]
        show = await self._fetch(show_id)
        if len(self._cache) >= _MAX_CACHED_SHOWS:
            self._cache.clear()
        self._cache[show_id] = (time.monotonic() + self.cache_s, show)
        return show

    async def _fetch(self, show_id: uuid.UUID) -> ShowInfo:
        try:
            response = await self.http.get(f"/shows/{show_id}")
        except httpx.HTTPError as exc:
            logger.warning("catalog_request_failed", extra={"error": type(exc).__name__})
            raise CatalogUnavailableError("The catalog is unavailable, try again shortly") from exc
        if response.status_code == 404:
            raise NotFoundError("Show not found")
        if response.status_code != 200:
            logger.warning("catalog_bad_status", extra={"status": response.status_code})
            raise CatalogUnavailableError("The catalog is unavailable, try again shortly")
        try:
            return ShowInfo.from_catalog(_Show.model_validate_json(response.content))
        except ValidationError as exc:
            logger.error("catalog_bad_payload", extra={"error": str(exc)[:200]})
            raise CatalogUnavailableError("The catalog returned an unexpected response") from exc
