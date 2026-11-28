"""Worker against real Postgres, Redis and RabbitMQ (test DB + vhost)."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta

import pytest
from aio_pika.abc import AbstractIncomingMessage, AbstractRobustConnection
from redis.asyncio import Redis
from sqlalchemy import inspect

from app.services.consumer import BookingConsumer
from app.services.processor import BookingCreated, BookingProcessor, PoisonMessageError, expire_stale
from app.tables import metadata
from seatsurge_common import messaging
from tests.conftest import Db, StubGateway, event, eventually, publish

pytestmark = pytest.mark.integration

StartConsumer = Callable[..., Awaitable[BookingConsumer]]


# --- schema contract ------------------------------------------------------------------------


async def test_worker_tables_match_the_booking_migrations(db: Db) -> None:
    def columns(sync_conn: object) -> dict[str, set[str]]:
        inspector = inspect(sync_conn)
        return {
            t.name: {c["name"] for c in inspector.get_columns(t.name, schema="booking")}
            for t in metadata.sorted_tables
        }

    async with db.engine.connect() as conn:
        actual = await conn.run_sync(columns)
    for table in metadata.sorted_tables:
        assert {c.name for c in table.columns} <= actual[table.name], table.name


# --- processor --------------------------------------------------------------------------------


async def test_approved_payment_confirms_and_issues_ticket(db: Db, redis: Redis) -> None:
    booking_id, show_id = await db.booking()
    processor = BookingProcessor(db.factory, StubGateway("approved"), redis)

    assert await processor.handle(BookingCreated(booking_id, show_id)) == "confirmed"

    assert await db.status(booking_id) == "CONFIRMED"
    ticket = await db.sql("SELECT code, qr_payload FROM tickets WHERE booking_id = :b", b=booking_id)
    assert len(ticket) == 1
    code, payload = ticket[0]
    assert len(code) == 10
    assert payload == f"SEATSURGE:1:{booking_id}:{code}"
    assert await db.seat_count(booking_id) == 2  # seats stay sold


async def test_declined_payment_fails_booking_and_releases_seats(db: Db, redis: Redis) -> None:
    booking_id, show_id = await db.booking()
    await redis.set(f"avail:{show_id}", "{}")
    processor = BookingProcessor(db.factory, StubGateway("declined"), redis)

    assert await processor.handle(BookingCreated(booking_id, show_id)) == "failed"

    assert await db.status(booking_id) == "FAILED"
    assert await db.seat_count(booking_id) == 0
    assert await redis.exists(f"avail:{show_id}") == 0  # availability cache invalidated


async def test_already_processed_booking_is_a_no_op(db: Db, redis: Redis) -> None:
    booking_id, show_id = await db.booking(status="CONFIRMED")
    gateway = StubGateway("declined")

    outcome = await BookingProcessor(db.factory, gateway, redis).handle(BookingCreated(booking_id, show_id))

    assert outcome == "duplicate"
    assert gateway.calls == []  # never charged twice
    assert await db.status(booking_id) == "CONFIRMED"


async def test_unknown_booking_is_poison(db: Db, redis: Redis) -> None:
    with pytest.raises(PoisonMessageError):
        await BookingProcessor(db.factory, StubGateway(), redis).handle(
            BookingCreated(uuid.uuid4(), uuid.uuid4())
        )


# --- sweeper ----------------------------------------------------------------------------------


async def test_sweeper_expires_old_pending_bookings_only(db: Db, redis: Redis) -> None:
    await db.sql(
        "UPDATE bookings SET status = 'EXPIRED' WHERE status = 'PENDING_PAYMENT'"
    )  # other tests' rows
    old, _ = await db.booking(age=timedelta(hours=1))
    fresh, _ = await db.booking()
    paid, _ = await db.booking(status="CONFIRMED", age=timedelta(hours=1))

    assert await expire_stale(db.factory, redis, timeout_s=900, batch_size=100) == 1

    assert (await db.status(old), await db.seat_count(old)) == ("EXPIRED", 0)
    assert (await db.status(fresh), await db.seat_count(fresh)) == ("PENDING_PAYMENT", 2)
    assert (await db.status(paid), await db.seat_count(paid)) == ("CONFIRMED", 2)


# --- consumer over RabbitMQ ------------------------------------------------------------------


@pytest.fixture
async def make_consumer(
    db: Db, redis: Redis, rabbit: AbstractRobustConnection
) -> AsyncIterator[StartConsumer]:
    consumers: list[BookingConsumer] = []

    async def start(gateway: StubGateway, max_attempts: int = 5) -> BookingConsumer:
        consumer = BookingConsumer(
            rabbit,
            BookingProcessor(db.factory, gateway, redis),
            prefetch=10,
            max_attempts=max_attempts,
            drain_timeout_s=10,
        )
        await consumer.start()
        consumers.append(consumer)
        return consumer

    yield start
    for consumer in consumers:
        await consumer.stop()


async def test_message_to_confirmed_end_to_end(
    db: Db, rabbit: AbstractRobustConnection, make_consumer: StartConsumer
) -> None:
    booking_id, show_id = await db.booking()
    await make_consumer(StubGateway("approved"))

    await publish(rabbit, event(booking_id, show_id))

    await eventually(lambda: _status_is(db, booking_id, "CONFIRMED"))


async def test_transient_error_is_retried_then_succeeds(
    db: Db, rabbit: AbstractRobustConnection, make_consumer: StartConsumer
) -> None:
    booking_id, show_id = await db.booking()
    gateway = StubGateway("error", "approved")
    await make_consumer(gateway)

    await publish(rabbit, event(booking_id, show_id))

    await eventually(lambda: _status_is(db, booking_id, "CONFIRMED"), timeout_s=10)  # retry after 1 s
    assert gateway.calls == [booking_id, booking_id]


async def test_poison_message_goes_to_dlq(
    rabbit: AbstractRobustConnection, make_consumer: StartConsumer
) -> None:
    await make_consumer(StubGateway())

    await publish(rabbit, b"this is not json")

    message = await _get(rabbit, messaging.WORKER_DLQ)
    assert message.body == b"this is not json"


async def test_after_max_attempts_message_goes_to_dlq(
    db: Db, rabbit: AbstractRobustConnection, make_consumer: StartConsumer
) -> None:
    booking_id, show_id = await db.booking()
    await make_consumer(StubGateway("error"), max_attempts=2)

    await publish(rabbit, event(booking_id, show_id))

    message = await _get(rabbit, messaging.WORKER_DLQ, timeout_s=10)  # attempt 1, retry after 1 s, attempt 2
    assert message.headers[messaging.ATTEMPT_HEADER] == 3
    assert "PaymentGatewayError" in str(message.headers["x-last-error"])
    assert await db.status(booking_id) == "PENDING_PAYMENT"  # the sweeper will expire it


async def test_duplicate_message_is_a_no_op(
    db: Db, rabbit: AbstractRobustConnection, make_consumer: StartConsumer
) -> None:
    booking_id, show_id = await db.booking()
    gateway = StubGateway("approved")
    consumer = await make_consumer(gateway)

    await publish(rabbit, event(booking_id, show_id))
    await eventually(lambda: _status_is(db, booking_id, "CONFIRMED"))
    await publish(rabbit, event(booking_id, show_id))  # the relay may publish twice (at-least-once)
    await eventually(lambda: _queue_empty_and_idle(rabbit, consumer))

    assert gateway.calls == [booking_id]
    tickets = await db.sql("SELECT count(*) FROM tickets WHERE booking_id = :b", b=booking_id)
    assert tickets == [(1,)]


async def test_graceful_shutdown_finishes_in_flight_message(
    db: Db, rabbit: AbstractRobustConnection, make_consumer: StartConsumer
) -> None:
    booking_id, show_id = await db.booking()
    consumer = await make_consumer(StubGateway("approved", delay_s=1.0))
    await publish(rabbit, event(booking_id, show_id))
    await eventually(lambda: _in_flight(consumer))

    await consumer.stop()  # SIGTERM path: stop consuming, drain, close

    assert await db.status(booking_id) == "CONFIRMED"
    assert await _depth(rabbit, messaging.WORKER_QUEUE) == 0  # acked, not redelivered


# --- helpers --------------------------------------------------------------------------------


async def _status_is(db: Db, booking_id: uuid.UUID, status: str) -> bool:
    return await db.status(booking_id) == status


async def _in_flight(consumer: BookingConsumer) -> bool:
    return consumer.in_flight > 0


async def _depth(rabbit: AbstractRobustConnection, queue: str) -> int:
    channel = await rabbit.channel()
    declared = await channel.declare_queue(queue, passive=True)
    await channel.close()
    return int(declared.declaration_result.message_count or 0)


async def _queue_empty_and_idle(rabbit: AbstractRobustConnection, consumer: BookingConsumer) -> bool:
    return await _depth(rabbit, messaging.WORKER_QUEUE) == 0 and consumer.in_flight == 0


async def _get(
    rabbit: AbstractRobustConnection, queue: str, timeout_s: float = 5.0
) -> AbstractIncomingMessage:
    channel = await rabbit.channel()
    q = await channel.get_queue(queue)
    found: AbstractIncomingMessage | None = None

    async def arrived() -> bool:
        nonlocal found
        found = await q.get(fail=False)
        return found is not None

    await eventually(arrived, timeout_s=timeout_s)
    assert found is not None
    await found.ack()
    return found
