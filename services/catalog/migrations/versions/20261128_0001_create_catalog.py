"""create catalog venues, seats, events, shows

Revision ID: 0001
Revises:
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "catalog"


def _id() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _ts(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "venues",
        _id(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("city", sa.String(100), nullable=False),
        sa.Column("address", sa.String(300), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_venues")),
        sa.UniqueConstraint("name", "city", name=op.f("uq_venues_name")),
        schema=S,
    )
    op.create_index(op.f("ix_venues_city"), "venues", ["city"], schema=S)

    op.create_table(
        "seats",
        _id(),
        sa.Column("venue_id", sa.Uuid(), nullable=False),
        sa.Column("section", sa.String(50), nullable=False),
        sa.Column("row", sa.String(10), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(30), nullable=False),
        sa.ForeignKeyConstraint(
            ["venue_id"], [f"{S}.venues.id"], name=op.f("fk_seats_venue_id_venues"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_seats")),
        sa.UniqueConstraint("venue_id", "section", "row", "number", name=op.f("uq_seats_venue_id")),
        schema=S,
    )

    op.create_table(
        "events",
        _id(),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("language", sa.String(30), nullable=False),
        sa.Column("duration_min", sa.Integer(), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint(
            "category IN ('movie', 'comedy', 'concert', 'sports')", name=op.f("ck_events_category_valid")
        ),
        sa.CheckConstraint("duration_min > 0", name=op.f("ck_events_duration_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_events")),
        schema=S,
    )
    op.create_index(op.f("ix_events_category"), "events", ["category"], schema=S)
    op.create_index(op.f("ix_events_language"), "events", ["language"], schema=S)

    op.create_table(
        "shows",
        _id(),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("venue_id", sa.Uuid(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("price_by_category", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(16), server_default="scheduled", nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint("status IN ('scheduled', 'cancelled')", name=op.f("ck_shows_status_valid")),
        sa.ForeignKeyConstraint(
            ["event_id"], [f"{S}.events.id"], name=op.f("fk_shows_event_id_events"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["venue_id"], [f"{S}.venues.id"], name=op.f("fk_shows_venue_id_venues"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shows")),
        schema=S,
    )
    op.create_index("ix_shows_event_id_starts_at", "shows", ["event_id", "starts_at"], schema=S)
    op.create_index("ix_shows_starts_at", "shows", ["starts_at"], schema=S)


def downgrade() -> None:
    op.drop_table("shows", schema=S)
    op.drop_table("events", schema=S)
    op.drop_table("seats", schema=S)
    op.drop_table("venues", schema=S)
