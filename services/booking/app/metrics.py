"""Booking business metrics (Prometheus default registry, exposed on /metrics by libs/common)."""

from prometheus_client import Counter, Gauge

HOLD_REQUESTS = Counter(
    "seat_hold_requests_total",
    "Hold attempts by result (created, conflict, user_has_hold, already_booked)",
    ["result"],
)
SEAT_HOLD_CONFLICTS = Counter(
    "seat_hold_conflicts_total", "Hold attempts refused because a seat was held or sold"
)
HOLDS_RELEASED = Counter("seat_holds_released_total", "Holds released by their owner")
BOOKINGS_CREATED = Counter("bookings_created_total", "Bookings created (status PENDING_PAYMENT)")
BOOKING_REJECTIONS = Counter(
    "booking_rejections_total",
    "Confirmations refused, by reason (hold_expired, seats_unavailable, not_on_sale, idempotency_key_reused)",
    ["reason"],
)
IDEMPOTENT_REPLAYS = Counter(
    "booking_idempotent_replays_total", "Confirmations answered from a stored booking"
)

OUTBOX_PUBLISHED = Counter("outbox_published_total", "Outbox events published and confirmed by RabbitMQ")
OUTBOX_PUBLISH_ERRORS = Counter("outbox_publish_errors_total", "Outbox batches that failed to publish")
OUTBOX_LAG = Gauge("outbox_lag_seconds", "Age of the oldest unpublished outbox event (0 when none)")
