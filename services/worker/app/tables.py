"""The booking-schema columns the worker reads and writes (ADR-0006 §5).

The schema is owned and migrated by services/booking. These Core tables are the worker's side of that
contract; tests/integration/test_contract.py checks them against the migrated database.
"""

from sqlalchemy import BigInteger, Column, DateTime, MetaData, String, Table, Uuid

SCHEMA = "booking"
metadata = MetaData(schema=SCHEMA)

bookings = Table(
    "bookings",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", Uuid),
    Column("show_id", Uuid),
    Column("status", String(20)),
    Column("amount_paise", BigInteger),
    Column("created_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True)),
)

booking_seats = Table(
    "booking_seats",
    metadata,
    Column("booking_id", Uuid, primary_key=True),
    Column("seat_id", Uuid, primary_key=True),
    Column("show_id", Uuid),
)

tickets = Table(
    "tickets",
    metadata,
    Column("booking_id", Uuid, primary_key=True),
    Column("code", String(16)),
    Column("qr_payload", String(200)),
    Column("issued_at", DateTime(timezone=True)),
)

PENDING_PAYMENT = "PENDING_PAYMENT"
CONFIRMED = "CONFIRMED"
FAILED = "FAILED"
EXPIRED = "EXPIRED"
