"""Outbox relay against real Postgres and RabbitMQ (vhost seatsurge-test)."""

import asyncio
import json
import uuid
from collections import Counter
from collections.abc import AsyncIterator

import pytest
from aio_pika.abc import AbstractRobustConnection
from sqlalchemy import text

from app.models import OutboxEvent
from app.services.relay import OutboxRelay, RabbitPublisher
from seatsurge_common import messaging
from tests.conftest import Stack

pytestmark = pytest.mark.integration


@pytest.fixture
async def relay_stack(stack: Stack) -> Stack:
    # Only this test's rows should be pending: mark leftovers from other tests as published.
    async with stack.app.state.db_engine.begin() as conn:
        await conn.execute(text("UPDATE outbox SET published_at = now() WHERE published_at IS NULL"))
    return stack


@pytest.fixture
async def rabbit(stack: Stack) -> AsyncIterator[AbstractRobustConnection]:
    connection = await messaging.connect(stack.settings, "booking-tests")
    async with connection:
        channel = await connection.channel()
        await messaging.declare_topology(channel)
        await (await channel.get_queue(messaging.WORKER_QUEUE)).purge()
        yield connection


async def _add_events(stack: Stack, n: int) -> list[str]:
    event_ids = [str(uuid.uuid4()) for _ in range(n)]
    async with stack.app.state.session_factory() as db:
        for eid in event_ids:
            db.add(
                OutboxEvent(
                    aggregate_id=uuid.uuid4(),
                    type=messaging.BOOKING_CREATED,
                    payload={"event_id": eid, "booking_id": str(uuid.uuid4())},
                    headers={"traceparent": "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"},
                )
            )
        await db.commit()
    return event_ids


async def _unpublished(stack: Stack, event_ids: list[str]) -> set[str]:
    rows = await stack.sql(
        "SELECT payload->>'event_id' FROM outbox"
        " WHERE published_at IS NULL AND payload->>'event_id' = ANY(:ids)",
        ids=event_ids,
    )
    return {r[0] for r in rows}


async def test_relay_publishes_with_confirms_and_marks_rows(
    relay_stack: Stack, rabbit: AbstractRobustConnection
) -> None:
    event_ids = await _add_events(relay_stack, 3)
    publisher = RabbitPublisher(rabbit, timeout_s=5)
    await publisher.start()
    relay = OutboxRelay(relay_stack.app.state.session_factory, publisher, batch_size=10)

    assert await relay.publish_batch() == 3

    assert await _unpublished(relay_stack, event_ids) == set()
    channel = await rabbit.channel()
    queue = await channel.get_queue(messaging.WORKER_QUEUE)
    received = []
    for _ in range(3):
        message = await queue.get(timeout=5)
        await message.ack()
        received.append(message)
    assert [json.loads(m.body)["event_id"] for m in received] == event_ids  # in outbox order
    assert str(received[0].headers["traceparent"]).startswith("00-0af765")
    assert received[0].delivery_mode == 2  # persistent


class FlakyPublisher:
    """Confirms the first `ok` messages, then fails like a broker nack or a dropped connection."""

    def __init__(self, ok: int) -> None:
        self.ok = ok
        self.sent: list[str] = []

    async def publish(self, event: OutboxEvent) -> None:
        if len(self.sent) >= self.ok:
            raise ConnectionError("broker went away")
        self.sent.append(event.payload["event_id"])


async def test_failed_publish_leaves_rows_unpublished_for_retry(relay_stack: Stack) -> None:
    event_ids = await _add_events(relay_stack, 4)
    publisher = FlakyPublisher(ok=1)
    relay = OutboxRelay(relay_stack.app.state.session_factory, publisher, batch_size=10)

    with pytest.raises(ConnectionError):
        await relay.publish_batch()

    # The confirmed one is marked; everything after the failure stays pending.
    assert await _unpublished(relay_stack, event_ids) == set(event_ids[1:])

    publisher.ok = 100  # broker is back
    assert await relay.publish_batch() == 3
    assert await _unpublished(relay_stack, event_ids) == set()


class HangingPublisher:
    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def publish(self, event: OutboxEvent) -> None:
        self.started.set()
        await asyncio.Event().wait()  # never confirmed


async def test_relay_killed_mid_publish_keeps_row_unpublished(relay_stack: Stack) -> None:
    event_ids = await _add_events(relay_stack, 1)
    publisher = HangingPublisher()
    relay = OutboxRelay(relay_stack.app.state.session_factory, publisher, batch_size=10)

    task = asyncio.create_task(relay.publish_batch())
    await asyncio.wait_for(publisher.started.wait(), timeout=5)
    task.cancel()  # the process dies before the broker confirmed
    with pytest.raises(asyncio.CancelledError):
        await task

    assert await _unpublished(relay_stack, event_ids) == set(event_ids)


class RecordingPublisher:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    async def publish(self, event: OutboxEvent) -> None:
        await asyncio.sleep(0.005)  # long enough for the other relay to try the same rows
        self.log.append(event.payload["event_id"])


async def test_two_relays_never_publish_the_same_row(relay_stack: Stack) -> None:
    event_ids = await _add_events(relay_stack, 40)
    log: list[str] = []
    factory = relay_stack.app.state.session_factory
    relays = [OutboxRelay(factory, RecordingPublisher(log), batch_size=5) for _ in range(2)]

    async def drain(relay: OutboxRelay) -> None:
        while await relay.publish_batch():
            pass

    await asyncio.gather(*(drain(r) for r in relays))

    mine = Counter(e for e in log if e in set(event_ids))
    assert set(mine) == set(event_ids)
    assert max(mine.values()) == 1
