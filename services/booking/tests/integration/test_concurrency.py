"""The critical guarantees under concurrency: a seat is held by one user and sold at most once."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.schemas.booking import BookingCreate
from app.services import bookings
from app.services.bookings import AvailabilityCache, Stores
from app.services.holds import Hold
from seatsurge_common.errors import AppError
from tests.conftest import Stack

pytestmark = pytest.mark.integration


async def test_200_parallel_holds_on_one_seat_exactly_one_wins(stack: Stack) -> None:
    show = stack.catalog.add_show()
    seat = next(iter(show.seats))
    users = [await stack.user() for _ in range(200)]

    responses = await asyncio.gather(*(u.hold(show, [seat]) for u in users))

    statuses = [r.status_code for r in responses]
    assert statuses.count(201) == 1, statuses
    assert statuses.count(409) == 199
    assert {r.json()["error"]["code"] for r in responses if r.status_code == 409} == {"seats_unavailable"}


async def test_parallel_overlapping_holds_never_share_a_seat(stack: Stack) -> None:
    """60 users each grab 3 seats out of 30, overlapping: every seat ends up with at most one holder."""
    show = stack.catalog.add_show(seats=30)
    seats = list(show.seats)
    users = [await stack.user() for _ in range(60)]
    wanted = [[seats[(i + k) % 30] for k in range(3)] for i in range(60)]

    responses = await asyncio.gather(*(u.hold(show, w) for u, w in zip(users, wanted, strict=True)))

    won = [r.json()["seat_ids"] for r in responses if r.status_code == 201]
    flat = [s for hold in won for s in hold]
    assert won
    assert len(flat) == len(set(flat))


class TrustingHolds:
    """A hold store that believes every hold is valid: simulates Redis failing open, so only Postgres
    stands between concurrent confirmations and a double sale."""

    def __init__(self, holds: dict[str, Hold]) -> None:
        self.holds = holds

    async def get(self, hold_id: str) -> Hold | None:
        return self.holds.get(hold_id)

    async def owns_all_seats(self, hold: Hold) -> bool:
        return True

    async def release_quietly(self, hold: Hold) -> None:
        return None


async def test_50_parallel_confirms_on_overlapping_seats_never_sell_a_seat_twice(stack: Stack) -> None:
    show = stack.catalog.add_show(seats=20)
    seats = list(show.seats)
    expires = datetime.now(UTC) + timedelta(minutes=5)
    attempts = {
        f"hold-{i}": Hold(
            hold_id=f"hold-{i}",
            user_id=uuid.uuid4(),
            show_id=show.id,
            seat_ids=tuple(seats[(i * 2 + k) % 20] for k in range(3)),  # neighbours overlap
            expires_at=expires,
        )
        for i in range(50)
    }
    stores = Stores(
        holds=TrustingHolds(attempts),  # type: ignore[arg-type]
        catalog=stack.catalog,
        cache=AvailabilityCache(stack.app.state.redis_holds, 0),
    )
    factory = stack.app.state.session_factory

    async def attempt(hold: Hold) -> str:
        async with factory() as db:
            try:
                await bookings.confirm(
                    db,
                    stores,
                    user_id=hold.user_id,
                    body=BookingCreate(hold_id=hold.hold_id),
                    idempotency_key=f"k-{hold.hold_id}",
                )
            except AppError as exc:
                return exc.code
            return "created"

    results = await asyncio.gather(*(attempt(h) for h in attempts.values()))

    assert results.count("created") >= 1
    assert set(results) <= {"created", "seats_unavailable"}
    duplicates = await stack.sql(
        "SELECT seat_id, count(*) FROM booking_seats WHERE show_id = :s GROUP BY seat_id HAVING count(*) > 1",
        s=show.id,
    )
    assert duplicates == []
    sold = await stack.sql("SELECT count(*) FROM booking_seats WHERE show_id = :s", s=show.id)
    assert sold == [(3 * results.count("created"),)]
