"""Holds, confirmation, idempotency, availability and access rules (real Postgres + Redis)."""

import asyncio
import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import text

from app.services.holds import seat_key
from tests.conftest import Stack, make_stack, stack_settings

pytestmark = pytest.mark.integration


# --- holds -------------------------------------------------------------------------------


async def test_hold_then_release(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice, bob = await stack.user(), await stack.user()
    seats = list(show.seats)[:3]

    held = await alice.hold(show, seats)
    assert held.status_code == 201, held.text
    hold_id = held.json()["hold_id"]
    assert (await bob.hold(show, seats[:1])).status_code == 409

    assert (await alice.release(hold_id)).status_code == 204

    assert (await bob.hold(show, seats[:1])).status_code == 201


async def test_conflict_lists_taken_seats_and_takes_nothing(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice, bob = await stack.user(), await stack.user()
    a, b, c = list(show.seats)[:3]
    assert (await alice.hold(show, [b])).status_code == 201

    response = await bob.hold(show, [a, b, c])

    assert response.status_code == 409
    body = response.json()["error"]
    assert body["code"] == "seats_unavailable"
    assert [d["message"] for d in body["details"]] == [str(b)]
    # all-or-nothing: a and c were not taken by the failed attempt
    redis = stack.app.state.redis_holds
    assert await redis.exists(seat_key(show.id, a), seat_key(show.id, c)) == 0


async def test_one_active_hold_per_user_per_show(stack: Stack) -> None:
    show, other = stack.catalog.add_show(), stack.catalog.add_show()
    alice = await stack.user()
    seats = list(show.seats)
    assert (await alice.hold(show, seats[:1])).status_code == 201

    second = await alice.hold(show, seats[1:2])

    assert second.status_code == 409
    assert second.json()["error"]["code"] == "hold_exists"
    assert (await alice.hold(other, list(other.seats)[:1])).status_code == 201  # other shows are fine


async def test_hold_validation(stack: Stack) -> None:
    show = stack.catalog.add_show(seats=20)
    alice = await stack.user()
    seats = list(show.seats)

    too_many = await alice.hold(show, seats[:11])
    unknown = await alice.hold(show, [uuid.uuid4()])
    duplicate = await alice.hold(show, [seats[0], seats[0]])
    missing_show = await alice.client.post(
        "/holds",
        json={"show_id": str(uuid.uuid4()), "seat_ids": [str(seats[0])]},
        headers={"X-CSRF-Token": alice.csrf},
    )

    assert (too_many.status_code, too_many.json()["error"]["code"]) == (422, "too_many_seats")
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (422, "unknown_seats")
    assert duplicate.status_code == 422
    assert missing_show.status_code == 404


async def test_past_and_cancelled_shows_are_not_on_sale(stack: Stack) -> None:
    past = stack.catalog.add_show(starts_in=timedelta(minutes=-5))
    cancelled = stack.catalog.add_show(status="cancelled")
    alice = await stack.user()

    for show in (past, cancelled):
        response = await alice.hold(show, list(show.seats)[:1])
        assert (response.status_code, response.json()["error"]["code"]) == (409, "show_not_on_sale")


async def test_holds_need_login_and_csrf(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice = await stack.user()
    body = {"show_id": str(show.id), "seat_ids": [str(next(iter(show.seats)))]}

    no_csrf = await alice.client.post("/holds", json=body)
    alice.client.cookies.set("sid", "x" * 43)  # a session id that doesn't exist
    anonymous = await alice.client.post("/holds", json=body, headers={"X-CSRF-Token": alice.csrf})

    assert anonymous.status_code == 401
    assert (no_csrf.status_code, no_csrf.json()["error"]["code"]) == (403, "csrf_failed")


async def test_cannot_see_or_release_someone_elses_hold(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice, mallory = await stack.user(), await stack.user()
    hold_id = (await alice.hold(show, list(show.seats)[:1])).json()["hold_id"]

    assert (await mallory.client.get(f"/holds/{hold_id}")).status_code == 404
    assert (await mallory.release(hold_id)).status_code == 404
    assert (await alice.client.get(f"/holds/{hold_id}")).status_code == 200


async def test_hold_expires() -> None:
    async for short in make_stack(stack_settings(hold_ttl_s=5)):
        show = short.catalog.add_show()
        alice, bob = await short.user(), await short.user()
        seat = list(show.seats)[:1]
        hold_id = (await alice.hold(show, seat)).json()["hold_id"]
        # Expire it now instead of sleeping 5 s: same effect as the TTL running out.
        redis = short.app.state.redis_holds
        for key in await redis.keys("*"):
            await redis.pexpire(key, 1)
        await asyncio.sleep(0.05)

        assert (await bob.hold(show, seat)).status_code == 201
        expired = await alice.confirm(hold_id)
        assert (expired.status_code, expired.json()["error"]["code"]) == (409, "hold_expired")


# --- confirmation --------------------------------------------------------------------------


async def test_confirm_creates_pending_booking_with_price_snapshot_and_outbox_row(stack: Stack) -> None:
    show = stack.catalog.add_show(seats=4, gold=50000, silver=30000)  # 2 GOLD, 2 SILVER
    alice = await stack.user()
    seats = list(show.seats)[1:3]  # one GOLD, one SILVER
    hold_id = (await alice.hold(show, seats)).json()["hold_id"]

    response = await alice.confirm(hold_id)

    assert response.status_code == 201, response.text
    booking = response.json()
    assert booking["status"] == "PENDING_PAYMENT"
    assert booking["amount_paise"] == 80000
    assert {s["category"] for s in booking["seats"]} == {"GOLD", "SILVER"}
    outbox = await stack.sql(
        "SELECT type, payload->>'booking_id', published_at FROM outbox WHERE aggregate_id = :id",
        id=booking["id"],
    )
    assert outbox == [("booking.created", booking["id"], None)]
    # Locks released after commit, hold record gone; the seats now count as booked.
    assert await stack.app.state.redis_holds.exists(*(seat_key(show.id, s) for s in seats)) == 0
    avail = (await alice.client.get(f"/shows/{show.id}/availability")).json()
    assert set(avail["booked"]) == {str(s) for s in seats}
    assert avail["held"] == []


async def test_sold_seats_cannot_be_held_again(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice, bob = await stack.user(), await stack.user()
    seat = list(show.seats)[:1]
    await alice.confirm((await alice.hold(show, seat)).json()["hold_id"])

    response = await bob.hold(show, seat)

    assert (response.status_code, response.json()["error"]["code"]) == (409, "seats_unavailable")
    assert await stack.app.state.redis_holds.exists(seat_key(show.id, seat[0])) == 0  # lock given back


async def test_idempotent_replay_returns_same_booking(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice = await stack.user()
    hold_id = (await alice.hold(show, list(show.seats)[:2])).json()["hold_id"]
    key = uuid.uuid4().hex

    first = await alice.confirm(hold_id, key)
    replay = await alice.confirm(hold_id, key)  # the hold is gone by now: answered from the DB

    assert first.status_code == replay.status_code == 201
    assert replay.headers["idempotent-replayed"] == "true"
    assert replay.json() == first.json()
    count = await stack.sql("SELECT count(*) FROM bookings WHERE idempotency_key = :k", k=key)
    assert count == [(1,)]


async def test_same_key_different_body_is_409(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice = await stack.user()
    seats = list(show.seats)
    key = uuid.uuid4().hex
    await alice.confirm((await alice.hold(show, seats[:1])).json()["hold_id"], key)
    second_hold = (await alice.hold(show, seats[1:2])).json()["hold_id"]

    response = await alice.confirm(second_hold, key)

    assert (response.status_code, response.json()["error"]["code"]) == (409, "idempotency_key_reused")


async def test_concurrent_replays_of_one_key_create_one_booking(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice = await stack.user()
    hold_id = (await alice.hold(show, list(show.seats)[:2])).json()["hold_id"]
    key = uuid.uuid4().hex

    responses = await asyncio.gather(*(alice.confirm(hold_id, key) for _ in range(10)))

    ok = [r for r in responses if r.status_code == 201]
    assert ok, [r.text for r in responses]
    assert len({r.json()["id"] for r in ok}) == 1
    # A request that arrives after the winner released the hold but before it can see the row is told
    # the hold expired; it never creates a second booking.
    assert all(r.status_code in (201, 409) for r in responses)
    count = await stack.sql("SELECT count(*) FROM bookings WHERE idempotency_key = :k", k=key)
    assert count == [(1,)]


async def test_idempotency_key_header_required(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice = await stack.user()
    hold_id = (await alice.hold(show, list(show.seats)[:1])).json()["hold_id"]

    missing = await alice.client.post(
        "/bookings", json={"hold_id": hold_id}, headers={"X-CSRF-Token": alice.csrf}
    )
    bad = await alice.confirm(hold_id, key="short")

    assert missing.status_code == bad.status_code == 422


async def test_cannot_confirm_someone_elses_hold(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice, mallory = await stack.user(), await stack.user()
    hold_id = (await alice.hold(show, list(show.seats)[:1])).json()["hold_id"]

    response = await mallory.confirm(hold_id)

    assert (response.status_code, response.json()["error"]["code"]) == (409, "hold_expired")


# --- reads ---------------------------------------------------------------------------------


async def test_my_bookings_and_detail_are_owner_only(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice, bob, admin = await stack.user(), await stack.user(), await stack.user("admin")
    seats = list(show.seats)
    booking_id = (await alice.confirm((await alice.hold(show, seats[:1])).json()["hold_id"])).json()["id"]
    await bob.confirm((await bob.hold(show, seats[1:2])).json()["hold_id"])

    mine = (await alice.client.get("/bookings")).json()
    assert [b["id"] for b in mine["items"]] == [booking_id]
    assert (await alice.client.get(f"/bookings/{booking_id}")).status_code == 200
    assert (await bob.client.get(f"/bookings/{booking_id}")).status_code == 404
    assert (await admin.client.get(f"/bookings/{booking_id}")).status_code == 200
    everyone = (await admin.client.get("/admin/bookings", params={"show_id": str(show.id)})).json()
    assert everyone["total"] == 2
    assert (await alice.client.get("/admin/bookings")).status_code == 403


async def test_availability_is_public_shows_holds_and_is_cached_briefly(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice = await stack.user()
    seats = list(show.seats)[:2]
    await alice.hold(show, seats)
    anonymous = httpx.AsyncClient(transport=httpx.ASGITransport(app=stack.app), base_url="https://b.test")

    async with anonymous:
        first = await anonymous.get(f"/shows/{show.id}/availability")
        second = await anonymous.get(f"/shows/{show.id}/availability")

    assert first.json() == {"show_id": str(show.id), "booked": [], "held": sorted(str(s) for s in seats)}
    assert (first.headers["x-cache"], second.headers["x-cache"]) == ("MISS", "HIT")


async def test_booking_detail_includes_ticket_once_issued(stack: Stack) -> None:
    show = stack.catalog.add_show()
    alice = await stack.user()
    booking = (await alice.confirm((await alice.hold(show, list(show.seats)[:1])).json()["hold_id"])).json()
    assert booking["ticket"] is None
    code = uuid.uuid4().hex[:10].upper()  # unique per run: the test DB keeps rows between runs
    async with stack.app.state.db_engine.begin() as conn:  # what the worker does on a successful payment
        await conn.execute(
            text("UPDATE bookings SET status = 'CONFIRMED' WHERE id = :id"), {"id": booking["id"]}
        )
        await conn.execute(
            text("INSERT INTO tickets (booking_id, code, qr_payload) VALUES (:id, :code, 'SEATSURGE:1:x')"),
            {"id": booking["id"], "code": code},
        )

    detail = (await alice.client.get(f"/bookings/{booking['id']}")).json()

    assert detail["status"] == "CONFIRMED"
    assert detail["ticket"]["code"] == code
