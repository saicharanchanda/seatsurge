"""RabbitMQ consumer for booking.created: manual ack, prefetch, TTL-queue retries, DLQ (ADR-0006 §1, §6)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage, AbstractQueue, AbstractRobustConnection
from opentelemetry import trace
from opentelemetry.trace import SpanKind

from app import metrics
from app.services.processor import BookingCreated, BookingProcessor, PoisonMessageError
from seatsurge_common.messaging import (
    ATTEMPT_HEADER,
    WORKER_DLQ,
    WORKER_QUEUE,
    declare_topology,
    retry_delay_ms,
    retry_queue,
)
from seatsurge_common.telemetry import context_from, tracer

logger = logging.getLogger(__name__)
_tracer = tracer(__name__)

ERROR_HEADER = "x-last-error"


def attempt_of(message: AbstractIncomingMessage) -> int:
    try:
        return max(1, int(str(message.headers.get(ATTEMPT_HEADER, 1))))
    except ValueError:
        return 1


class BookingConsumer:
    def __init__(
        self,
        connection: AbstractRobustConnection,
        processor: BookingProcessor,
        *,
        prefetch: int,
        max_attempts: int,
        drain_timeout_s: float,
    ) -> None:
        self.connection = connection
        self.processor = processor
        self.prefetch = prefetch
        self.max_attempts = max_attempts
        self.drain_timeout_s = drain_timeout_s
        self._channel: AbstractChannel | None = None
        self._queue: AbstractQueue | None = None
        self._tag: str | None = None
        self._inflight: set[asyncio.Task[Any]] = set()

    async def start(self) -> None:
        # publisher_confirms: a retry/DLQ copy is acked by the broker before we ack the original.
        self._channel = await self.connection.channel(publisher_confirms=True)
        await self._channel.set_qos(prefetch_count=self.prefetch)
        await declare_topology(self._channel)
        self._queue = await self._channel.get_queue(WORKER_QUEUE)
        self._tag = await self._queue.consume(self._on_message)
        logger.info("consumer_started", extra={"queue": WORKER_QUEUE, "prefetch": self.prefetch})

    async def _on_message(self, message: AbstractIncomingMessage) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._inflight.add(task)
        try:
            await self.handle(message)
        finally:
            if task is not None:
                self._inflight.discard(task)

    async def handle(self, message: AbstractIncomingMessage) -> None:
        # Continue the booking's trace: under the aio-pika consumer span if the instrumentation made one,
        # otherwise straight from the message's traceparent header.
        parent = (
            None if trace.get_current_span().get_span_context().is_valid else context_from(message.headers)
        )
        with _tracer.start_as_current_span(
            "booking.created process",
            context=parent,
            kind=SpanKind.CONSUMER,
            attributes={"messaging.system": "rabbitmq", "messaging.message.id": message.message_id or ""},
        ) as span:
            span.set_attribute("seatsurge.attempt", attempt_of(message))
            await self._handle(message)

    async def _handle(self, message: AbstractIncomingMessage) -> None:
        attempt = attempt_of(message)
        try:
            event = BookingCreated.parse(message.body)
            outcome = await self.processor.handle(event)
        except PoisonMessageError as exc:
            metrics.MESSAGES.labels("poison").inc()
            logger.error("poison_message", extra={"message_id": message.message_id, "error": str(exc)})
            await message.reject(requeue=False)  # the main queue's DLX routes it to the DLQ
            return
        except Exception as exc:  # transient (gateway, DB, Redis) or a bug: retry with backoff
            await self._retry_or_dead_letter(message, attempt, exc)
            return
        metrics.MESSAGES.labels(outcome).inc()
        await message.ack()

    async def _retry_or_dead_letter(
        self, message: AbstractIncomingMessage, attempt: int, exc: Exception
    ) -> None:
        if self._channel is None:
            await message.nack(requeue=True)
            return
        # Copy our own headers only: RabbitMQ owns x-death / x-first-death.
        headers = {
            k: v for k, v in (message.headers or {}).items() if not k.startswith(("x-death", "x-first-death"))
        }
        headers[ATTEMPT_HEADER] = attempt + 1
        headers[ERROR_HEADER] = f"{type(exc).__name__}: {exc}"[:200]
        if attempt >= self.max_attempts:
            target, outcome = WORKER_DLQ, "dead_lettered"
        else:
            target, outcome = retry_queue(retry_delay_ms(attempt)), "retried"
        copy = aio_pika.Message(
            body=message.body,
            headers=headers,
            content_type=message.content_type,
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=message.message_id,
            type=message.type,
            timestamp=message.timestamp,
        )
        try:
            await self._channel.default_exchange.publish(copy, routing_key=target)
        except Exception:
            logger.exception("retry_publish_failed")
            await message.nack(requeue=True)  # keep it; it'll be redelivered
            return
        await message.ack()
        metrics.MESSAGES.labels(outcome).inc()
        log = logger.error if outcome == "dead_lettered" else logger.warning
        log(
            "message_" + outcome,
            extra={
                "message_id": message.message_id,
                "attempt": attempt,
                "target": target,
                "error": type(exc).__name__,
            },
        )

    async def stop(self) -> None:
        """Stop receiving, let in-flight messages finish (bounded), then close the channel."""
        if self._queue is not None and self._tag is not None:
            await self._queue.cancel(self._tag)
            self._tag = None
        if self._inflight:
            logger.info("consumer_draining", extra={"in_flight": len(self._inflight)})
            _, pending = await asyncio.wait(set(self._inflight), timeout=self.drain_timeout_s)
            if pending:
                logger.warning("consumer_drain_timeout", extra={"unfinished": len(pending)})
        if self._channel is not None and not self._channel.is_closed:
            await self._channel.close()  # unacked prefetched messages go back to the queue
        logger.info("consumer_stopped")

    @property
    def in_flight(self) -> int:
        return len(self._inflight)
