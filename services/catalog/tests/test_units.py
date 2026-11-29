"""Unit tests: no containers needed."""

import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.seed import DAYS, VENUES, build_seed
from app.services.cache import EVENTS_GENERATION_KEY, CatalogCache, _list_key

TZ = ZoneInfo("Asia/Kolkata")
START = date(2026, 12, 1)


# --- seed data -------------------------------------------------------------------------


def test_seed_shape() -> None:
    data = build_seed(START, TZ)

    assert len(data.venues) == 5
    assert "Shilpakala Vedika" in {v.name for v in data.venues}
    assert all(100 <= v.seat_count <= 300 for v in data.venues)
    assert len(data.events) == 20
    assert Counter(e.category for e in data.events) == {"movie": 8, "comedy": 4, "concert": 4, "sports": 4}


def test_every_event_has_shows_within_14_days() -> None:
    data = build_seed(START, TZ)
    first, last = (
        datetime.combine(START, datetime.min.time(), TZ),
        datetime.combine(START + timedelta(days=DAYS), datetime.min.time(), TZ),
    )

    assert {i for i, *_ in data.shows} == set(range(len(data.events)))
    assert all(first <= at < last for _, _, at, _ in data.shows)


def test_no_double_booked_hall_and_prices_cover_seat_categories() -> None:
    data = build_seed(START, TZ)
    categories = {v.key: {s.category for s in v.sections} for v in VENUES}

    slots = [(venue, at) for _, venue, at, _ in data.shows]
    assert len(slots) == len(set(slots))
    for _, venue, _, prices in data.shows:
        assert set(prices) == categories[venue]
        assert all(isinstance(p, int) and p > 0 for p in prices.values())  # integer paise


def test_seed_is_deterministic() -> None:
    assert build_seed(START, TZ).shows == build_seed(START, TZ).shows


# --- cache -----------------------------------------------------------------------------


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def set(self, key: str, value: str, ex: int) -> None:
        self.data[key] = value

    async def incr(self, key: str) -> int:
        self.data[key] = str(int(self.data.get(key, "0")) + 1)
        return int(self.data[key])

    async def delete(self, *keys: str) -> None:
        for k in keys:
            self.data.pop(k, None)


class DownRedis:
    async def get(self, key: str) -> None:
        raise RedisConnectionError("down")

    async def set(self, key: str, value: str, ex: int) -> None:
        raise RedisConnectionError("down")

    async def incr(self, key: str) -> None:
        raise RedisConnectionError("down")

    async def delete(self, *keys: str) -> None:
        raise RedisConnectionError("down")


def test_list_key_ignores_param_order() -> None:
    assert _list_key("1", {"a": 1, "b": 2}) == _list_key("1", {"b": 2, "a": 1})
    assert _list_key("1", {"a": 1}) != _list_key("2", {"a": 1})


async def test_generation_bump_hides_every_cached_list() -> None:
    redis = FakeRedis()
    cache = CatalogCache(redis, 60, 60)  # type: ignore[arg-type]
    _, key = await cache.get_event_list({"city": "x"})
    assert key is not None
    await cache.set_event_list(key, '{"items": []}')
    assert (await cache.get_event_list({"city": "x"}))[0] == '{"items": []}'

    await cache.invalidate_event_lists()

    assert redis.data[EVENTS_GENERATION_KEY] == "1"
    assert (await cache.get_event_list({"city": "x"}))[0] is None


@pytest.mark.parametrize("op", ["list", "show", "invalidate"])
async def test_redis_down_degrades_to_misses_not_errors(op: str) -> None:
    cache = CatalogCache(DownRedis(), 60, 60)  # type: ignore[arg-type]
    if op == "list":
        assert await cache.get_event_list({"city": "x"}) == (None, None)  # no key: caller skips the write
    elif op == "show":
        assert await cache.get_show(uuid.uuid4()) is None
    else:
        await cache.invalidate_event_lists()
        await cache.invalidate_shows([uuid.uuid4()])


def test_flash_sale_venue_has_exactly_100_seats_and_prices_for_each_category() -> None:
    from app.seed import FLASH_PRICES, FLASH_VENUE  # noqa: PLC0415

    assert FLASH_VENUE.seat_count == 100
    assert {s.category for s in FLASH_VENUE.sections} == set(FLASH_PRICES)
