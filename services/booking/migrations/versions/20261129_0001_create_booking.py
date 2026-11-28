"""create booking bookings, booking_seats, outbox

Revision ID: 0001
Revises:
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "booking"


def _ts(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "bookings",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("show_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(20), server_default="PENDING_PAYMENT", nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bookings")),
        sa.CheckConstraint(
            "status IN ('PENDING_PAYMENT', 'CONFIRMED', 'FAILED', 'EXPIRED')",
            name=op.f("ck_bookings_status_valid"),
        ),
        sa.CheckConstraint("amount_paise >= 0", name=op.f("ck_bookings_amount_non_negative")),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_bookings_user_id_idempotency_key"),
        schema=S,
    )
    op.create_index("ix_bookings_show_id", "bookings", ["show_id"], schema=S)
    op.create_index("ix_bookings_user_id_created_at", "bookings", ["user_id", "created_at"], schema=S)
    op.create_index("ix_bookings_status_created_at", "bookings", ["status", "created_at"], schema=S)

    op.create_table(
        "booking_seats",
        sa.Column("booking_id", sa.Uuid(), nullable=False),
        sa.Column("seat_id", sa.Uuid(), nullable=False),
        sa.Column("show_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(30), nullable=False),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("price_paise", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("booking_id", "seat_id", name=op.f("pk_booking_seats")),
        sa.ForeignKeyConstraint(
            ["booking_id"],
            [f"{S}.bookings.id"],
            name=op.f("fk_booking_seats_booking_id_bookings"),
            ondelete="CASCADE",
        ),
        # The final guarantee that a seat is never sold twice for the same show.
        sa.UniqueConstraint("show_id", "seat_id", name="uq_booking_seats_show_id_seat_id"),
        schema=S,
    )

    op.create_table(
        "outbox",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("aggregate_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("headers", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        _ts("created_at"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox")),
        schema=S,
    )
    op.create_index(
        "ix_outbox_unpublished", "outbox", ["id"], schema=S, postgresql_where=sa.text("published_at IS NULL")
    )


def downgrade() -> None:
    op.drop_table("outbox", schema=S)
    op.drop_table("booking_seats", schema=S)
    op.drop_table("bookings", schema=S)
