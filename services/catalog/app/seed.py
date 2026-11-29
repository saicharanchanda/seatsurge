"""Demo data for Hyderabad: `make seed` (or `make seed reset=1` to replace existing catalog data).

    python -m app.seed [--reset]

Five venues with real names and seat maps of 100-300 seats, 20 fictional events (movies, comedy,
concerts, sports) and shows for the next 14 days. Deterministic for a given start date, so the demo
looks the same on every machine. Runs inside the catalog image as catalog_svc (ADR-0002).
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, insert, select, text

from app.models import Event, Seat, Show, Venue
from app.services.cache import CatalogCache
from app.settings import Settings
from seatsurge_common.db import create_engine, create_session_factory
from seatsurge_common.logging import configure_logging
from seatsurge_common.redis import create_redis

DAYS = 14
CITY = "Hyderabad"


@dataclass(frozen=True)
class Section:
    name: str
    category: str
    rows: str  # one letter per row, e.g. "ABC"
    seats_per_row: int


@dataclass(frozen=True)
class VenueSpec:
    key: str
    name: str
    address: str
    kind: str  # "multiplex" | "auditorium" | "stadium"
    sections: tuple[Section, ...]
    prices: dict[str, int]  # base paise per category

    @property
    def seat_count(self) -> int:
        return sum(len(s.rows) * s.seats_per_row for s in self.sections)


@dataclass(frozen=True)
class EventSpec:
    title: str
    category: str
    language: str
    duration_min: int
    description: str


@dataclass
class SeedData:
    venues: list[VenueSpec]
    events: list[EventSpec]
    # (event index, venue key, starts_at, prices)
    shows: list[tuple[int, str, datetime, dict[str, int]]] = field(default_factory=list)


VENUES = [
    VenueSpec(
        "shilpakala",
        "Shilpakala Vedika",
        "Hitech City Main Rd, Madhapur, Hyderabad 500081",
        "auditorium",
        (
            Section("Platinum", "PLATINUM", "ABC", 20),
            Section("Gold", "GOLD", "DEFGHI", 20),
            Section("Silver", "SILVER", "JKLMNO", 20),
        ),
        {"PLATINUM": 2_499_00, "GOLD": 1_499_00, "SILVER": 799_00},
    ),
    VenueSpec(
        "amb",
        "AMB Cinemas",
        "Sarath City Capital Mall, Kondapur, Hyderabad 500084",
        "multiplex",
        (
            Section("Recliner", "RECLINER", "AB", 10),
            Section("Prime", "PRIME", "CDEFGHIJ", 15),
            Section("Classic", "CLASSIC", "KLMN", 15),
        ),
        {"RECLINER": 550_00, "PRIME": 350_00, "CLASSIC": 250_00},
    ),
    VenueSpec(
        "pvr",
        "PVR Inorbit",
        "Inorbit Mall, Hitech City, Hyderabad 500081",
        "multiplex",
        (
            Section("Recliner", "RECLINER", "A", 12),
            Section("Prime", "PRIME", "BCDEFGHI", 16),
            Section("Classic", "CLASSIC", "JK", 20),
        ),
        {"RECLINER": 500_00, "PRIME": 320_00, "CLASSIC": 220_00},
    ),
    VenueSpec(
        "prasads",
        "Prasads Multiplex",
        "NTR Marg, Necklace Road, Hyderabad 500063",
        "multiplex",
        (
            Section("Premium", "PREMIUM", "ABCDE", 20),
            Section("Executive", "EXECUTIVE", "FGHIJKLM", 15),
            Section("Normal", "NORMAL", "NO", 15),
        ),
        {"PREMIUM": 300_00, "EXECUTIVE": 220_00, "NORMAL": 150_00},
    ),
    VenueSpec(
        "gachibowli",
        "Gachibowli Indoor Stadium",
        "Old Mumbai Hwy, Gachibowli, Hyderabad 500032",
        "stadium",
        (
            Section("Courtside", "COURTSIDE", "AB", 25),
            Section("Lower Tier", "LOWER_TIER", "CDEFGH", 25),
            Section("Upper Tier", "UPPER_TIER", "IJKL", 25),
        ),
        {"COURTSIDE": 1_999_00, "LOWER_TIER": 799_00, "UPPER_TIER": 399_00},
    ),
]

# Fictional titles, so the demo never implies a real film or artist is playing.
EVENTS = [
    EventSpec(
        "Godavari Express",
        "movie",
        "Telugu",
        155,
        "A night train, a missing heirloom and one very long journey.",
    ),
    EventSpec("Charminar Nights", "movie", "Hindi", 140, "Old-city romance told over a single Ramzan night."),
    EventSpec(
        "The Last Monsoon", "movie", "English", 128, "A climate scientist races the season she predicted."
    ),
    EventSpec("Kakatiya", "movie", "Telugu", 168, "Historical epic of a dynasty and the fort it built."),
    EventSpec(
        "Biryani & Bullets", "movie", "Hindi", 132, "A caterer is mistaken for a hitman at a society wedding."
    ),
    EventSpec("Neon Deccan", "movie", "English", 118, "Cyber-thriller set in Hyderabad's tech corridor."),
    EventSpec("Vetri", "movie", "Tamil", 150, "A kabaddi coach takes a village team to the nationals."),
    EventSpec("Second Wedding", "movie", "Telugu", 136, "Two families, one venue, and a double booking."),
    EventSpec(
        "Hyderabadi Hungama",
        "comedy",
        "Hindi",
        90,
        "Stand-up about the city, its traffic and its biryani wars.",
    ),
    EventSpec("Telugu Laughter Riot", "comedy", "Telugu", 100, "Four comics, one mic, zero chill."),
    EventSpec(
        "Startup Life", "comedy", "English", 75, "Stand-up special on pitch decks, layoffs and free snacks."
    ),
    EventSpec("Open Mic Madness", "comedy", "English", 120, "New voices from the city's open-mic circuit."),
    EventSpec(
        "Sufi Nights by the Lake", "concert", "Hindi", 150, "Qawwali and Sufi classics under the stars."
    ),
    EventSpec(
        "Tollywood Live Orchestra",
        "concert",
        "Telugu",
        180,
        "Film hits from five decades, live with a 40-piece orchestra.",
    ),
    EventSpec(
        "Indie Rock Showcase", "concert", "English", 160, "Five independent bands from across South India."
    ),
    EventSpec(
        "Carnatic Evening", "concert", "Tamil", 120, "Vocal and violin recital in the Carnatic tradition."
    ),
    EventSpec(
        "City Hoops Final", "sports", "English", 120, "Hyderabad inter-club basketball championship final."
    ),
    EventSpec(
        "Badminton Premier Showcase",
        "sports",
        "English",
        180,
        "Exhibition matches with national-ranked players.",
    ),
    EventSpec(
        "Kabaddi Exhibition Night",
        "sports",
        "Hindi",
        90,
        "Pro-style kabaddi exhibition between two city sides.",
    ),
    EventSpec("Table Tennis Masters", "sports", "English", 150, "Invitational singles and doubles."),
]

MOVIE_TIMES = (time(10, 30), time(14, 15), time(18, 30), time(21, 45))
EVENING = time(19, 30)
MATINEE = time(16, 0)
SPORTS_TIME = time(18, 0)


def build_seed(start: date, tz: ZoneInfo, rng_seed: int = 42) -> SeedData:
    """Pure: the full demo data set for 14 days starting at ``start`` (no database access)."""
    # Not security-sensitive: only shuffles demo dates, seeded so every run is identical.
    rng = random.Random(rng_seed)  # noqa: S311
    data = SeedData(venues=list(VENUES), events=list(EVENTS))
    taken: set[tuple[str, datetime]] = set()  # each venue is one hall: one show per time slot
    multiplexes = [v.key for v in VENUES if v.kind == "multiplex"]
    by_key = {v.key: v for v in VENUES}
    days = [start + timedelta(days=d) for d in range(DAYS)]

    def add(event_idx: int, venue_key: str, day: date, at: time) -> bool:
        starts_at = datetime.combine(day, at, tz)
        if (venue_key, starts_at) in taken:
            return False
        taken.add((venue_key, starts_at))
        surge = 1.2 if day.weekday() >= 4 else 1.0  # Fri-Sun cost a little more
        prices = {c: int(round(p * surge, -2)) for c, p in by_key[venue_key].prices.items()}
        data.shows.append((event_idx, venue_key, starts_at, prices))
        return True

    def add_n(event_idx: int, venue_key: str, candidates: list[tuple[date, time]], n: int) -> None:
        """Book ``n`` free (day, time) slots for the event, trying the candidates in random order."""
        booked = 0
        for day, at in rng.sample(candidates, len(candidates)):
            booked += add(event_idx, venue_key, day, at)
            if booked == n:
                return

    # Films: each runs in two of the three multiplexes; each hall rotates its films through its
    # four daily slots, so every slot is used and every film gets screen time every day.
    movies = [i for i, e in enumerate(EVENTS) if e.category == "movie"]
    lineup: dict[str, list[int]] = {k: [] for k in multiplexes}
    for n, idx in enumerate(movies):
        lineup[multiplexes[n % 3]].append(idx)
        lineup[multiplexes[(n + 1) % 3]].append(idx)
    for venue_key, films in lineup.items():
        for d, day in enumerate(days):
            for s, slot in enumerate(MOVIE_TIMES):
                add(films[(d * len(MOVIE_TIMES) + s) % len(films)], venue_key, day, slot)

    # Live shows: Fri-Sun matinees and evenings. Stand-up plays the auditorium; concerts alternate
    # between the auditorium and the stadium; sports play the stadium on any day.
    live_slots = [(d, t) for d in days if d.weekday() >= 4 for t in (MATINEE, EVENING)]
    concerts = 0
    for idx, event in enumerate(EVENTS):
        if event.category == "comedy":
            add_n(idx, "shilpakala", live_slots, 2)
        elif event.category == "concert":
            add_n(idx, ("shilpakala", "gachibowli")[concerts % 2], live_slots, 2)
            concerts += 1
        elif event.category == "sports":
            add_n(idx, "gachibowli", [(d, SPORTS_TIME) for d in days], 2)
    return data


async def apply_seed(settings: Settings, data: SeedData, reset: bool) -> str:
    engine = create_engine(settings)
    try:
        async with create_session_factory(engine)() as db:
            existing = await db.scalar(select(func.count()).select_from(Venue))
            if existing and not reset:
                return (
                    f"Catalog already has {existing} venues: nothing changed. "
                    "Use `make seed reset=1` to replace it."
                )
            if reset:
                await db.execute(
                    text("TRUNCATE catalog.shows, catalog.seats, catalog.events, catalog.venues CASCADE")
                )

            venue_ids: dict[str, uuid.UUID] = {}
            for v in data.venues:
                venue = Venue(name=v.name, city=CITY, address=v.address)
                db.add(venue)
                await db.flush()
                venue_ids[v.key] = venue.id
                await db.execute(
                    insert(Seat),
                    [
                        {
                            "venue_id": venue.id,
                            "section": s.name,
                            "row": r,
                            "number": n,
                            "category": s.category,
                        }
                        for s in v.sections
                        for r in s.rows
                        for n in range(1, s.seats_per_row + 1)
                    ],
                )
            event_ids: list[uuid.UUID] = []
            for e in data.events:
                event = Event(
                    title=e.title,
                    category=e.category,
                    language=e.language,
                    duration_min=e.duration_min,
                    description=e.description,
                )
                db.add(event)
                await db.flush()
                event_ids.append(event.id)
            await db.execute(
                insert(Show),
                [
                    {
                        "event_id": event_ids[i],
                        "venue_id": venue_ids[vk],
                        "starts_at": at,
                        "price_by_category": prices,
                    }
                    for i, vk, at, prices in data.shows
                ],
            )
            await db.commit()
    finally:
        await engine.dispose()

    redis = create_redis(settings, db=settings.cache_redis_db)
    try:
        await CatalogCache(redis, 1, 1).invalidate_event_lists()  # cached lists predate the new data
    finally:
        await redis.aclose()
    seats = sum(v.seat_count for v in data.venues)
    return (
        f"Seeded {len(data.venues)} venues ({seats} seats), {len(data.events)} events, "
        f"{len(data.shows)} shows."
    )


FLASH_PRICES = {"GOLD": 99900, "SILVER": 49900}
FLASH_VENUE = VenueSpec(
    key="flash",
    name="SeatSurge Flash Arena",
    address="Load-test hall (not a real venue)",
    kind="auditorium",
    sections=(Section("Front", "GOLD", "ABCDE", 10), Section("Back", "SILVER", "FGHIJ", 10)),  # 100 seats
    prices=FLASH_PRICES,
)


async def create_flash_sale_show(settings: Settings) -> uuid.UUID:
    """A fresh show with exactly 100 free seats for `make loadtest`. Reuses the venue and event; every call
    adds a new show (starting tomorrow), so each load test starts from an empty seat map."""
    engine = create_engine(settings)
    try:
        async with create_session_factory(engine)() as db:
            venue = (
                await db.execute(select(Venue).where(Venue.name == FLASH_VENUE.name, Venue.city == CITY))
            ).scalar_one_or_none()
            if venue is None:
                venue = Venue(name=FLASH_VENUE.name, city=CITY, address=FLASH_VENUE.address)
                db.add(venue)
                await db.flush()
                await db.execute(
                    insert(Seat),
                    [
                        {
                            "venue_id": venue.id,
                            "section": s.name,
                            "row": r,
                            "number": n,
                            "category": s.category,
                        }
                        for s in FLASH_VENUE.sections
                        for r in s.rows
                        for n in range(1, s.seats_per_row + 1)
                    ],
                )
            title = "Flash Sale: Midnight Premiere"
            event = (await db.execute(select(Event).where(Event.title == title))).scalar_one_or_none()
            if event is None:
                event = Event(
                    title=title,
                    category="movie",
                    language="Telugu",
                    duration_min=150,
                    description="100 seats, 1,000 fans, 10 seconds. Created by `make loadtest`.",
                )
                db.add(event)
                await db.flush()
            show = Show(
                event_id=event.id,
                venue_id=venue.id,
                starts_at=datetime.now(UTC) + timedelta(days=1),
                price_by_category=FLASH_PRICES,
            )
            db.add(show)
            await db.commit()
            return show.id
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.seed", description="Load Hyderabad demo data.")
    parser.add_argument("--reset", action="store_true", help="delete all catalog data first")
    parser.add_argument(
        "--flash-sale", action="store_true", help="create a fresh 100-seat show; print its id on stdout"
    )
    args = parser.parse_args(argv)
    settings = Settings()
    configure_logging(f"{settings.service_name}-seed", settings.environment, "WARNING")
    if args.flash_sale:
        print(asyncio.run(create_flash_sale_show(settings)))
        return 0
    tz = ZoneInfo(settings.timezone)
    now = datetime.now(UTC)
    data = build_seed(now.astimezone(tz).date(), tz)
    data.shows = [s for s in data.shows if s[2] > now]  # today's shows that already started are skipped
    print(asyncio.run(apply_seed(settings, data, args.reset)), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
