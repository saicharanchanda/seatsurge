"""Transactional outbox relay (ADR-0005 §4). No FastAPI imports.

Loop: lock a batch of unpublished rows with ``FOR UPDATE SKIP LOCKED``, publish each one and wait for the
broker's confirm, set ``published_at``, commit. Guarantees:

- A row is marked published only after RabbitMQ confirmed it (publisher confirms + mandatory routing).
- If publishing fails or the process dies mid-batch, the unmarked rows stay unpublished and are retried.
- Several relays can run at once: SKIP LOCKED gives each one different rows.
- At-least-once: a crash between the broker's confirm and the commit republishes that row later, so
  consumers deduplicate (the worker checks the booking's status before acting).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from datetime import UTC, datetime
from typing import Protocol

import aio_pika
from aio_pika.abc import AbstractExchange, AbstractRobustConnection
from opentelemetry.trace import SpanKind
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import metrics
from app.models import OutboxEvent
from seatsurge_common.messaging import declare_topology
from seatsurge_common.telemetry import context_from, tracer

logger = logging.getLogger(__name__)
_tracer = tracer(__name__)


class Publisher(Protocol):
    async def publish(self, event: OutboxEvent) -> None:
        """Return only once the broker has confirmed the message; raise otherwise."""


class RabbitPublisher:
    def __init__(self, connection: AbstractRobustConnection, timeout_s: float) -> None:
        self.connection = connection
        self.timeout_s = timeout_s
        self._exchange: AbstractExchange | None = None

    async def start(self) -> None:
        # publisher_confirms: publish() waits for the broker's ack. on_return_raises: an unroutable
        # message (mandatory=True, no queue bound) raises instead of vanishing.
        channel = await self.connection.channel(publisher_confirms=True, on_return_raises=True)
        self._exchange = await declare_topology(channel)

    async def publish(self, event: OutboxEvent) -> None:
        if self._exchange is None:
            raise RuntimeError("RabbitPublisher.start() was not called")
        # Publish inside a span that continues the booking request's trace (stored with the outbox row);
        # the aio-pika instrumentation then writes this span's context into the message headers.
        with _tracer.start_as_current_span(
            f"{event.type} publish",
            context=context_from(event.headers),
            kind=SpanKind.PRODUCER,
            attributes={"messaging.system": "rabbitmq", "messaging.destination.name": event.type},
        ):
            await self._publish(event)

    async def _publish(self, event: OutboxEvent) -> None:
        assert self._exchange is not None  # noqa: S101 - checked by publish()
        message = aio_pika.Message(
            body=json.dumps(event.payload).encode(),
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=str(event.payload.get("event_id", event.id)),
            type=event.type,
            timestamp=event.created_at,
            headers={k: str(v) for k, v in (event.headers or {}).items()},
        )
        await self._exchange.publish(message, routing_key=event.type, mandatory=True, timeout=self.timeout_s)


class OutboxRelay:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        publisher: Publisher,
        *,
        batch_size: int = 100,
        idle_sleep_s: float = 0.2,
        error_backoff_s: float = 2.0,
    ) -> None:
        self.session_factory = session_factory
        self.publisher = publisher
        self.batch_size = batch_size
        self.idle_sleep_s = idle_sleep_s
        self.error_backoff_s = error_backoff_s

    async def publish_batch(self) -> int:
        """Publish up to batch_size rows. Returns how many were published; re-raises a publish error
        after committing the rows that did succeed (so they're not sent again)."""
        published = 0
        error: Exception | None = None
        async with self.session_factory() as db, db.begin():
            rows = (
                await db.scalars(
                    select(OutboxEvent)
                    .where(OutboxEvent.published_at.is_(None))
                    .order_by(OutboxEvent.id)
                    .limit(self.batch_size)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for row in rows:
                try:
                    await self.publisher.publish(row)
                except Exception as exc:  # broker down, nack, unroutable, timeout: keep the row
                    error = exc
                    break
                row.published_at = datetime.now(UTC)
                published += 1
        metrics.OUTBOX_PUBLISHED.inc(published)
        if error is not None:
            raise error
        return published

    async def refresh_lag(self) -> float:
        async with self.session_factory() as db:
            oldest = await db.scalar(
                select(func.min(OutboxEvent.created_at)).where(OutboxEvent.published_at.is_(None))
            )
        lag = 0.0 if oldest is None else max(0.0, (datetime.now(UTC) - oldest).total_seconds())
        metrics.OUTBOX_LAG.set(lag)
        return lag

    async def run(self, stop: asyncio.Event) -> None:
        logger.info("relay_started", extra={"batch_size": self.batch_size})
        while not stop.is_set():
            try:
                published = await self.publish_batch()
                if published < self.batch_size:
                    await self.refresh_lag()
            except Exception as exc:
                metrics.OUTBOX_PUBLISH_ERRORS.inc()
                logger.warning(
                    "relay_batch_failed", extra={"error": type(exc).__name__, "detail": str(exc)[:200]}
                )
                await _sleep_or_stop(stop, self.error_backoff_s)
                continue
            if published < self.batch_size:  # caught up: poll again shortly
                await _sleep_or_stop(stop, self.idle_sleep_s)
        logger.info("relay_stopped")


async def _sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), timeout=seconds)
