"""Worker metrics (Prometheus default registry, exposed on /metrics by libs/common)."""

from prometheus_client import Counter, Histogram

MESSAGES = Counter(
    "worker_messages_total",
    "booking.created messages by outcome (confirmed, failed, duplicate, retried, dead_lettered, poison)",
    ["outcome"],
)
BOOKINGS_CONFIRMED = Counter("bookings_confirmed_total", "Bookings confirmed after a successful payment")
BOOKINGS_FAILED = Counter("bookings_failed_total", "Bookings failed (payment declined); seats released")
BOOKINGS_EXPIRED = Counter(
    "bookings_expired_total", "Pending bookings expired by the sweeper; seats released"
)
PAYMENT_SECONDS = Histogram(
    "payment_duration_seconds",
    "Simulated payment call duration by result",
    ["result"],
    buckets=(0.05, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, 5),
)
# Booking created → final status. The "payment lag" SLO (< 30 s) is measured on this histogram.
PAYMENT_LAG_SECONDS = Histogram(
    "booking_payment_lag_seconds",
    "Time from booking creation to its final payment status",
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300),
)
