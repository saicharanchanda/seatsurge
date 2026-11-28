"""create booking tickets

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "booking"


def upgrade() -> None:
    # Issued by the worker when payment succeeds (ADR-0006). One ticket per booking.
    op.create_table(
        "tickets",
        sa.Column("booking_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(16), nullable=False),
        sa.Column("qr_payload", sa.String(200), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("booking_id", name=op.f("pk_tickets")),
        sa.ForeignKeyConstraint(
            ["booking_id"],
            [f"{S}.bookings.id"],
            name=op.f("fk_tickets_booking_id_bookings"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("code", name=op.f("uq_tickets_code")),
        schema=S,
    )


def downgrade() -> None:
    op.drop_table("tickets", schema=S)
