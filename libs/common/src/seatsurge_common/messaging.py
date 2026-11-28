"""RabbitMQ connection settings and the shared topology (ADR-0005, ADR-0006).

Both the booking outbox relay (publisher) and the worker (consumer) call :func:`declare_topology`, so
their declarations can never disagree: RabbitMQ refuses to re-declare a queue with other arguments.

    booking relay ──booking.created──► [seatsurge.events] (topic) ──► worker.booking-created ──► worker
                                                                            │  ▲
                        worker on a retryable error: publish a copy to ─────┘  │ dead-letters back
                        worker.booking-created.retry.<delay>ms (x-message-ttl) ─┘ when the TTL expires
                        after the last attempt, or on a poison message: ──► worker.booking-created.dlq

Retry queues use the default exchange ("") and dead-letter straight back to the main queue, so a retry is
seen only by the worker and not by any other queue bound to ``booking.created``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aio_pika
import aio_pika.exceptions
from aio_pika.abc import AbstractChannel, AbstractExchange, AbstractRobustConnection
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

EVENTS_EXCHANGE = "seatsurge.events"
BOOKING_CREATED = "booking.created"

WORKER_QUEUE = "worker.booking-created"
WORKER_DLQ = f"{WORKER_QUEUE}.dlq"
# Delay before attempt 2, 3, 4, ... Later attempts reuse the last delay. Part of the topology: changing a
# value creates a new retry queue (the old one drains and can be deleted).
RETRY_DELAYS_MS: tuple[int, ...] = (1_000, 5_000, 25_000)

ATTEMPT_HEADER = "x-attempt"


def retry_queue(delay_ms: int) -> str:
    return f"{WORKER_QUEUE}.retry.{delay_ms}ms"


def retry_delay_ms(attempt: int) -> int:
    """Delay before re-delivering a message whose ``attempt``-th processing failed (attempt >= 1)."""
    return RETRY_DELAYS_MS[min(attempt, len(RETRY_DELAYS_MS)) - 1]


class RabbitSettings(BaseSettings):
    """Mixin for services that talk to RabbitMQ."""

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore", frozen=True)

    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = Field(default=5672, ge=1, le=65535)
    rabbitmq_user: str = "guest"
    rabbitmq_password: SecretStr = SecretStr("guest")
    rabbitmq_vhost: str = "/"
    rabbitmq_timeout_s: float = Field(default=5.0, gt=0)


async def connect(
    settings: RabbitSettings, name: str, *, attempts: int = 10, delay_s: float = 2.0
) -> AbstractRobustConnection:
    """A robust connection: aio-pika reconnects and re-declares channels after a broker restart.

    The *first* connect is retried too: RabbitMQ reports healthy a moment before its AMQP listener
    accepts connections, and a process that crashes at start-up just to be restarted is noisy.
    """
    for attempt in range(1, attempts + 1):
        try:
            return await aio_pika.connect_robust(
                host=settings.rabbitmq_host,
                port=settings.rabbitmq_port,
                login=settings.rabbitmq_user,
                password=settings.rabbitmq_password.get_secret_value(),
                virtualhost=settings.rabbitmq_vhost,
                timeout=settings.rabbitmq_timeout_s,
                client_properties={"connection_name": name},
            )
        except (OSError, aio_pika.exceptions.AMQPConnectionError) as exc:
            if attempt == attempts:
                raise
            logger.warning("rabbitmq_connect_retry", extra={"attempt": attempt, "error": type(exc).__name__})
            await asyncio.sleep(delay_s)
    raise AssertionError("unreachable")  # pragma: no cover


async def declare_topology(channel: AbstractChannel) -> AbstractExchange:
    """Declare the exchange, the worker queue, its retry queues and the dead-letter queue (idempotent).

    Returns the events exchange.
    """
    exchange = await channel.declare_exchange(EVENTS_EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
    await channel.declare_queue(WORKER_DLQ, durable=True)
    main_args: dict[str, Any] = {
        # A message the worker rejects without requeue (e.g. it crashed decoding it) goes to the DLQ.
        "x-dead-letter-exchange": "",
        "x-dead-letter-routing-key": WORKER_DLQ,
    }
    queue = await channel.declare_queue(WORKER_QUEUE, durable=True, arguments=main_args)
    await queue.bind(exchange, routing_key=BOOKING_CREATED)
    for delay in RETRY_DELAYS_MS:
        await channel.declare_queue(
            retry_queue(delay),
            durable=True,
            arguments={
                "x-message-ttl": delay,
                "x-dead-letter-exchange": "",
                "x-dead-letter-routing-key": WORKER_QUEUE,
            },
        )
    return exchange


async def ping(connection: AbstractRobustConnection) -> None:
    """Raise if the broker connection is down. Used by ``/readyz``."""
    if connection.is_closed:
        raise ConnectionError("RabbitMQ connection is closed")
