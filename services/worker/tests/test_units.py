"""Unit tests: no containers needed."""

import json
import random
import uuid

import pytest

from app.services.payments import PaymentGatewayError, SimulatedGateway
from app.services.processor import (
    TICKET_ALPHABET,
    BookingCreated,
    PoisonMessageError,
    new_ticket_code,
    qr_payload,
)
from tests.conftest import stack_settings


def test_parse_booking_created() -> None:
    booking_id, show_id = uuid.uuid4(), uuid.uuid4()
    body = json.dumps({"booking_id": str(booking_id), "show_id": str(show_id), "extra": 1}).encode()
    assert BookingCreated.parse(body) == BookingCreated(booking_id, show_id)


@pytest.mark.parametrize("body", [b"not json", b"{}", b'{"booking_id": "nope", "show_id": "x"}', b"[]"])
def test_malformed_messages_are_poison(body: bytes) -> None:
    with pytest.raises(PoisonMessageError):
        BookingCreated.parse(body)


def test_ticket_codes_are_unambiguous_and_unique_enough() -> None:
    codes = {new_ticket_code() for _ in range(2000)}
    assert len(codes) == 2000
    assert all(len(c) == 10 and set(c) <= set(TICKET_ALPHABET) for c in codes)
    assert not set("01ILO") & set(TICKET_ALPHABET)
    assert qr_payload(uuid.UUID(int=1), "ABC").startswith("SEATSURGE:1:00000000-")


def _gateway(decline: float, error: float, seed: int = 7) -> SimulatedGateway:
    return SimulatedGateway(0, 0, decline_rate=decline, error_rate=error, rng=random.Random(seed))  # noqa: S311


async def test_simulator_extremes() -> None:
    assert await _gateway(0, 0).charge(uuid.uuid4(), 100) == "approved"
    assert await _gateway(1, 0).charge(uuid.uuid4(), 100) == "declined"
    with pytest.raises(PaymentGatewayError):
        await _gateway(0, 1).charge(uuid.uuid4(), 100)


async def test_simulator_rates_are_roughly_right() -> None:
    gateway = _gateway(decline=0.2, error=0.1, seed=42)
    results = {"approved": 0, "declined": 0, "error": 0}
    for _ in range(2000):
        try:
            results[await gateway.charge(uuid.uuid4(), 100)] += 1
        except PaymentGatewayError:
            results["error"] += 1
    assert 150 < results["error"] < 250
    assert 330 < results["declined"] < 470


def test_latency_range_validated() -> None:
    with pytest.raises(ValueError, match="PAYMENT_LATENCY_MS_MAX"):
        stack_settings(payment_latency_ms_min=500, payment_latency_ms_max=100)
