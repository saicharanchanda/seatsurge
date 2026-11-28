"""Catalog API against real Postgres + Redis (in-process app). Needs `make up`."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from tests.conftest import Catalog

pytestmark = pytest.mark.integration


# --- public reads ----------------------------------------------------------------------


async def test_list_events_in_city(admin: Catalog) -> None:
    venue = await admin.venue()
    event = await admin.event("City Film")
    await admin.show(event, venue, in_days=2)
    await admin.show(event, venue, in_days=1)

    response = await admin.client.get("/events", params={"city": admin.city.upper()})  # case-insensitive

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["title"] == "City Film"
    next_show = datetime.fromisoformat(item["next_show_at"])
    assert timedelta(hours=23) < next_show - datetime.now(UTC) < timedelta(hours=25)  # the earliest show


async def test_pagination(admin: Catalog) -> None:
    venue = await admin.venue()
    for n in range(3):
        await admin.show(await admin.event(f"Film {n}"), venue, in_days=1 + n)

    page1 = (await admin.client.get("/events", params={"city": admin.city, "size": 2})).json()
    page2 = (await admin.client.get("/events", params={"city": admin.city, "size": 2, "page": 2})).json()

    assert page1["total"] == page2["total"] == 3
    assert [e["title"] for e in page1["items"]] == ["Film 0", "Film 1"]  # soonest show first
    assert [e["title"] for e in page2["items"]] == ["Film 2"]


async def test_filters_category_language_and_dates(admin: Catalog) -> None:
    venue = await admin.venue()
    await admin.show(await admin.event("Telugu Film", "movie", "Telugu"), venue, in_days=1)
    await admin.show(await admin.event("Hindi Comedy", "comedy", "Hindi"), venue, in_days=5)

    async def titles(**params: str) -> list[str]:
        body = (await admin.client.get("/events", params={"city": admin.city, **params})).json()
        return [e["title"] for e in body["items"]]

    assert await titles(category="comedy") == ["Hindi Comedy"]
    assert await titles(language="telugu") == ["Telugu Film"]
    in_4_days = (datetime.now(UTC) + timedelta(days=4)).date().isoformat()
    assert await titles(date_from=in_4_days) == ["Hindi Comedy"]


async def test_invalid_filters_rejected(catalog: Catalog) -> None:
    for params in (
        {"size": "500"},
        {"category": "opera"},
        {"date_from": "2026-12-10", "date_to": "2026-12-01"},
    ):
        assert (await catalog.client.get("/events", params=params)).status_code == 422


async def test_cancelled_shows_are_not_listed(admin: Catalog) -> None:
    venue = await admin.venue()
    show = await admin.show(await admin.event(), venue)

    assert (await admin.patch(f"/admin/shows/{show}", {"status": "cancelled"})).status_code == 204

    assert (await admin.client.get("/events", params={"city": admin.city})).json()["total"] == 0


async def test_event_detail_lists_upcoming_shows(admin: Catalog) -> None:
    venue = await admin.venue()
    event = await admin.event("Detail Film")
    await admin.show(event, venue, in_days=1)
    await admin.show(event, venue, in_days=3)

    body = (await admin.client.get(f"/events/{event}")).json()

    assert body["title"] == "Detail Film"
    assert len(body["upcoming_shows"]) == 2
    assert body["upcoming_shows"][0]["venue"]["city"] == admin.city


async def test_show_detail_has_full_seat_map(admin: Catalog) -> None:
    show = await admin.show(await admin.event(), await admin.venue())

    body = (await admin.client.get(f"/shows/{show}")).json()

    assert body["seat_count"] == 50
    assert {s["category"] for s in body["seats"]} == {"GOLD", "SILVER"}
    assert body["price_by_category"] == {"GOLD": 50000, "SILVER": 30000}
    first = body["seats"][0]
    assert (first["section"], first["row"], first["number"]) == ("Back", "C", 1)


async def test_unknown_ids_are_404(catalog: Catalog) -> None:
    missing = uuid.uuid4()
    for path in (f"/events/{missing}", f"/shows/{missing}"):
        response = await catalog.client.get(path)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


# --- cache-aside and invalidation ------------------------------------------------------


async def test_event_list_is_cached(admin: Catalog) -> None:
    await admin.show(await admin.event(), await admin.venue())

    first = await admin.client.get("/events", params={"city": admin.city})
    second = await admin.client.get("/events", params={"city": admin.city})

    assert (first.headers["x-cache"], second.headers["x-cache"]) == ("MISS", "HIT")
    assert first.json() == second.json()


async def test_admin_event_edit_invalidates_list_and_show_detail(admin: Catalog) -> None:
    event = await admin.event("Old Title")
    show = await admin.show(event, await admin.venue())
    await admin.client.get("/events", params={"city": admin.city})
    await admin.client.get(f"/shows/{show}")  # both now cached

    assert (await admin.patch(f"/admin/events/{event}", {"title": "New Title"})).status_code == 204

    listing = await admin.client.get("/events", params={"city": admin.city})
    detail = await admin.client.get(f"/shows/{show}")
    assert listing.headers["x-cache"] == "MISS"
    assert listing.json()["items"][0]["title"] == "New Title"
    assert detail.headers["x-cache"] == "MISS"
    assert detail.json()["event"]["title"] == "New Title"


async def test_admin_price_change_invalidates_show_detail(admin: Catalog) -> None:
    show = await admin.show(await admin.event(), await admin.venue(), gold=50000)
    assert (await admin.client.get(f"/shows/{show}")).json()["price_by_category"]["GOLD"] == 50000
    assert (await admin.client.get(f"/shows/{show}")).headers["x-cache"] == "HIT"

    response = await admin.patch(
        f"/admin/shows/{show}", {"price_by_category": {"GOLD": 65000, "SILVER": 30000}}
    )
    assert response.status_code == 204

    after = await admin.client.get(f"/shows/{show}")
    assert after.headers["x-cache"] == "MISS"
    assert after.json()["price_by_category"]["GOLD"] == 65000


async def test_new_show_appears_in_cached_list(admin: Catalog) -> None:
    venue = await admin.venue()
    await admin.show(await admin.event("First"), venue, in_days=1)
    assert (await admin.client.get("/events", params={"city": admin.city})).json()["total"] == 1

    await admin.show(await admin.event("Second"), venue, in_days=2)

    assert (await admin.client.get("/events", params={"city": admin.city})).json()["total"] == 2


# --- admin authorisation and validation ------------------------------------------------


async def test_admin_writes_require_session(catalog: Catalog) -> None:
    response = await catalog.post(
        "/admin/events", {"title": "X", "category": "movie", "language": "Telugu", "duration_min": 90}
    )
    assert response.status_code == 401


async def test_users_cannot_write(catalog: Catalog) -> None:
    await catalog.login_as("user")
    response = await catalog.post(
        "/admin/events", {"title": "X", "category": "movie", "language": "Telugu", "duration_min": 90}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


async def test_admin_writes_require_csrf(admin: Catalog) -> None:
    response = await admin.client.post(
        "/admin/events", json={"title": "X", "category": "movie", "language": "Telugu", "duration_min": 90}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"


async def test_show_prices_must_match_venue_categories(admin: Catalog) -> None:
    venue, event = await admin.venue(), await admin.event()
    response = await admin.post(
        "/admin/shows",
        {
            "event_id": str(event),
            "venue_id": str(venue),
            "starts_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            "price_by_category": {"GOLD": 50000},  # SILVER missing
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_prices"


async def test_show_must_start_in_the_future(admin: Catalog) -> None:
    venue, event = await admin.venue(), await admin.event()
    response = await admin.post(
        "/admin/shows",
        {
            "event_id": str(event),
            "venue_id": str(venue),
            "starts_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
            "price_by_category": {"GOLD": 50000, "SILVER": 30000},
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_start"


async def test_negative_price_rejected(admin: Catalog) -> None:
    show = await admin.show(await admin.event(), await admin.venue())
    response = await admin.patch(f"/admin/shows/{show}", {"price_by_category": {"GOLD": -1, "SILVER": 0}})
    assert response.status_code == 422


async def test_duplicate_venue_is_409(admin: Catalog) -> None:
    await admin.venue("Same Hall")
    response = await admin.post(
        "/admin/venues",
        {
            "name": "Same Hall",
            "city": admin.city,
            "address": "2 Test Road",
            "sections": [{"name": "All", "category": "GOLD", "rows": ["A"], "seats_per_row": 5}],
        },
    )
    assert response.status_code == 409
