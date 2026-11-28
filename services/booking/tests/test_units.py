"""Unit tests: no containers needed."""

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.schemas.booking import BookingCreate, HoldCreate
from app.services.bookings import request_hash
from app.services.catalog_client import CatalogClient, CatalogUnavailableError, ShowInfo, _Show
from app.services.holds import Hold
from seatsurge_common.errors import NotFoundError
from seatsurge_common.messaging import RETRY_DELAYS_MS, retry_delay_ms, retry_queue

SHOW_ID = uuid.uuid4()
SEAT_ID = uuid.uuid4()


def _show_json(status: str = "scheduled") -> dict[str, object]:
    return {
        "id": str(SHOW_ID),
        "starts_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        "status": status,
        "price_by_category": {"GOLD": 50000},
        "event": {
            "id": str(uuid.uuid4()),
            "title": "x",
            "category": "movie",
            "language": "x",
            "duration_min": 1,
        },
        "venue": {"id": str(uuid.uuid4()), "name": "Hall", "city": "Hyd", "address": "1"},
        "seat_count": 1,
        "seats": [{"id": str(SEAT_ID), "section": "Gold", "row": "B", "number": 7, "category": "GOLD"}],
    }


def _client(handler: httpx.MockTransport, cache_s: float = 5) -> CatalogClient:
    return CatalogClient(httpx.AsyncClient(transport=handler, base_url="http://catalog"), cache_s)


async def test_catalog_client_parses_and_caches() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json=_show_json())

    client = _client(httpx.MockTransport(handler))

    show = await client.get_show(SHOW_ID)
    await client.get_show(SHOW_ID)
    await client.get_show(SHOW_ID, fresh=True)

    assert show.seats[SEAT_ID].label == "Gold · B7"
    assert show.on_sale(datetime.now(UTC))
    assert calls == [f"/shows/{SHOW_ID}", f"/shows/{SHOW_ID}"]  # second read cached, fresh bypasses


@pytest.mark.parametrize(
    ("status", "error"),
    [(404, NotFoundError), (500, CatalogUnavailableError), (200, CatalogUnavailableError)],
)
async def test_catalog_client_errors(status: int, error: type[Exception]) -> None:
    body = {"unexpected": True} if status == 200 else {}
    client = _client(httpx.MockTransport(lambda _: httpx.Response(status, json=body)))
    with pytest.raises(error):
        await client.get_show(SHOW_ID)


async def test_catalog_unreachable_is_503() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = _client(httpx.MockTransport(handler))
    with pytest.raises(CatalogUnavailableError):
        await client.get_show(SHOW_ID)


def test_cancelled_or_started_shows_are_not_on_sale() -> None:
    cancelled = ShowInfo.from_catalog(_Show.model_validate(_show_json("cancelled")))
    assert not cancelled.on_sale(datetime.now(UTC))
    scheduled = ShowInfo.from_catalog(_Show.model_validate(_show_json()))
    assert not scheduled.on_sale(datetime.now(UTC) + timedelta(days=2))


def test_hold_round_trips_through_json() -> None:
    hold = Hold("h1", uuid.uuid4(), uuid.uuid4(), (uuid.uuid4(), uuid.uuid4()), datetime.now(UTC))
    assert Hold.from_json(hold.to_json()) == hold


def test_request_hash_depends_only_on_the_body() -> None:
    assert request_hash(BookingCreate(hold_id="a")) == request_hash(BookingCreate(hold_id="a"))
    assert request_hash(BookingCreate(hold_id="a")) != request_hash(BookingCreate(hold_id="b"))


def test_hold_request_rejects_duplicates_and_empty() -> None:
    with pytest.raises(ValueError, match="duplicates"):
        HoldCreate(show_id=SHOW_ID, seat_ids=[SEAT_ID, SEAT_ID])
    with pytest.raises(ValueError, match="at least 1"):
        HoldCreate(show_id=SHOW_ID, seat_ids=[])


def test_retry_schedule() -> None:
    assert [retry_delay_ms(a) for a in (1, 2, 3, 4, 9)] == [1000, 5000, 25000, 25000, 25000]
    assert retry_queue(RETRY_DELAYS_MS[0]) == "worker.booking-created.retry.1000ms"
