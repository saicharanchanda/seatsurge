"""Payment simulator (ADR-0006 §3). No FastAPI imports."""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from dataclasses import dataclass
from typing import Literal, Protocol

from app import metrics

PaymentResult = Literal["approved", "declined"]


class PaymentGatewayError(Exception):
    """Transient: the gateway timed out or was unavailable. The message is retried."""


class PaymentGateway(Protocol):
    async def charge(self, booking_id: uuid.UUID, amount_paise: int) -> PaymentResult:
        """Charge once per booking id (the idempotency key a real gateway would deduplicate on)."""


@dataclass
class SimulatedGateway:
    latency_ms_min: int
    latency_ms_max: int
    decline_rate: float
    error_rate: float
    rng: random.Random

    async def charge(self, booking_id: uuid.UUID, amount_paise: int) -> PaymentResult:
        start = time.perf_counter()
        await asyncio.sleep(self.rng.uniform(self.latency_ms_min, self.latency_ms_max) / 1000)
        roll = self.rng.random()
        if roll < self.error_rate:
            metrics.PAYMENT_SECONDS.labels("error").observe(time.perf_counter() - start)
            raise PaymentGatewayError("simulated gateway timeout")
        result: PaymentResult = "declined" if roll < self.error_rate + self.decline_rate else "approved"
        metrics.PAYMENT_SECONDS.labels(result).observe(time.perf_counter() - start)
        return result
