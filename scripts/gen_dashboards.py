"""Generate the Grafana dashboards in deploy/compose/grafana/dashboards/ (provisioned read-only).

Dashboards are code: edit this file, run `python scripts/gen_dashboards.py`, commit the JSON. Writing the
panels from a few helpers keeps units, datasources and layout consistent across dashboards.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

OUT = Path(__file__).resolve().parents[1] / "deploy" / "compose" / "grafana" / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}

BOOKING_CONFIRM = 'job="booking",method="POST",route="/bookings"'
HOLDS = 'job="booking",method="POST",route="/holds"'


class Board:
    def __init__(
        self, uid: str, title: str, description: str, refresh: str = "10s", time_from: str = "now-1h"
    ):
        self.uid, self.title, self.description = uid, title, description
        self.refresh, self.time_from = refresh, time_from
        self.panels: list[dict[str, Any]] = []
        self.variables: list[dict[str, Any]] = []
        self._x = self._y = 0
        self._row_h = 0

    def _place(self, w: int, h: int) -> dict[str, int]:
        if self._x + w > 24:
            self._x, self._y = 0, self._y + self._row_h
            self._row_h = 0
        pos = {"x": self._x, "y": self._y, "w": w, "h": h}
        self._x += w
        self._row_h = max(self._row_h, h)
        return pos

    def row(self, title: str) -> None:
        self._x, self._y = 0, self._y + self._row_h
        self._row_h = 1
        self.panels.append(
            {"type": "row", "title": title, "collapsed": False, "gridPos": self._place(24, 1), "panels": []}
        )
        self._x, self._y, self._row_h = 0, self._y + 1, 0

    def _panel(
        self, kind: str, title: str, targets: list[dict[str, Any]], w: int, h: int, **extra: Any
    ) -> None:
        self.panels.append(
            {
                "type": kind,
                "title": title,
                "datasource": extra.pop("datasource", PROM),
                "gridPos": self._place(w, h),
                "targets": targets,
                **extra,
            }
        )

    def timeseries(
        self,
        title: str,
        *exprs: tuple[str, str],
        unit: str = "short",
        w: int = 12,
        h: int = 8,
        stack: bool = False,
        description: str = "",
    ) -> None:
        targets = [
            {"expr": e, "legendFormat": legend, "refId": chr(65 + i)} for i, (e, legend) in enumerate(exprs)
        ]
        custom: dict[str, Any] = {"lineWidth": 2, "fillOpacity": 12, "showPoints": "never"}
        if stack:
            custom["stacking"] = {"mode": "normal"}
        self._panel(
            "timeseries",
            title,
            targets,
            w,
            h,
            description=description,
            fieldConfig={"defaults": {"unit": unit, "custom": custom}, "overrides": []},
            options={"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}},
        )

    def stat(
        self,
        title: str,
        expr: str,
        unit: str = "short",
        w: int = 4,
        h: int = 4,
        thresholds: list[tuple[float | None, str]] | None = None,
        description: str = "",
    ) -> None:
        steps = [{"value": v, "color": c} for v, c in (thresholds or [(None, "green")])]
        self._panel(
            "stat",
            title,
            [{"expr": expr, "refId": "A", "instant": True}],
            w,
            h,
            description=description,
            fieldConfig={
                "defaults": {"unit": unit, "thresholds": {"mode": "absolute", "steps": steps}},
                "overrides": [],
            },
            options={
                "reduceOptions": {"calcs": ["lastNotNull"]},
                "colorMode": "background",
                "graphMode": "area",
            },
        )

    def logs(self, title: str, expr: str, w: int = 24, h: int = 10) -> None:
        self._panel(
            "logs",
            title,
            [{"expr": expr, "refId": "A"}],
            w,
            h,
            datasource=LOKI,
            options={
                "showTime": True,
                "wrapLogMessage": True,
                "enableLogDetails": True,
                "sortOrder": "Descending",
            },
        )

    def variable(self, name: str, query: str, label: str) -> None:
        self.variables.append(
            {
                "name": name,
                "label": label,
                "type": "query",
                "datasource": PROM,
                "query": {"query": query, "refId": "v"},
                "definition": query,
                "refresh": 2,
                "includeAll": False,
                "current": {},
            }
        )

    def json(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "title": self.title,
            "description": self.description,
            "tags": ["seatsurge"],
            "timezone": "browser",
            "schemaVersion": 39,
            "version": 1,
            "editable": False,
            "graphTooltip": 1,
            "refresh": self.refresh,
            "time": {"from": self.time_from, "to": "now"},
            "templating": {"list": self.variables},
            "annotations": {"list": []},
            "panels": [{"id": i + 1, **p} for i, p in enumerate(self.panels)],
        }


def p95(selector: str, window: str = "1m") -> str:
    return f"histogram_quantile(0.95, sum by (le) (rate(http_server_request_duration_seconds_bucket{{{selector}}}[{window}])))"


def platform() -> Board:
    b = Board(
        "seatsurge-platform", "SeatSurge · Platform overview", "Is everything up, and how is the edge doing?"
    )
    b.row("Health")
    for job in ("auth", "catalog", "booking", "booking-relay", "worker"):
        b.stat(
            job,
            f'sum(up{{job="{job}"}}) or vector(0)',
            w=4,
            thresholds=[(None, "red"), (1, "green")],
            description="Replicas answering scrapes",
        )
    b.stat(
        "DLQ messages",
        'max(rabbitmq_detailed_queue_messages{queue="worker.booking-created.dlq"}) or vector(0)',
        thresholds=[(None, "green"), (1, "red")],
    )
    b.row("Edge (Traefik)")
    b.timeseries(
        "Requests / s by service",
        ("sum by (service) (rate(traefik_service_requests_total[1m]))", "{{service}}"),
        unit="reqps",
        stack=True,
    )
    b.timeseries(
        "5xx ratio by service",
        (
            # `or … * 0`: a service with no 5xx shows 0 instead of "No data".
            '(sum by (service) (rate(traefik_service_requests_total{code=~"5.."}[1m]))'
            " or sum by (service) (rate(traefik_service_requests_total[1m])) * 0)"
            " / sum by (service) (rate(traefik_service_requests_total[1m]))",
            "{{service}}",
        ),
        unit="percentunit",
    )
    b.timeseries(
        "p95 latency by service (edge)",
        (
            "histogram_quantile(0.95, sum by (le, service) (rate(traefik_service_request_duration_seconds_bucket[1m])))",
            "{{service}}",
        ),
        unit="s",
    )
    b.timeseries(
        "Memory (RSS) by job",
        ('sum by (job) (process_resident_memory_bytes{job!~"prometheus|rabbitmq.*"})', "{{job}}"),
        unit="bytes",
    )
    b.row("Business")
    b.stat("Bookings created (range)", "sum(increase(bookings_created_total[$__range]))", w=6)
    b.stat("Confirmed (range)", "sum(increase(bookings_confirmed_total[$__range]))", w=6)
    b.stat(
        "Failed (range)", "sum(increase(bookings_failed_total[$__range]))", w=6, thresholds=[(None, "orange")]
    )
    b.stat(
        "Expired (range)", "sum(increase(bookings_expired_total[$__range]))", w=6, thresholds=[(None, "blue")]
    )
    return b


def red() -> Board:
    b = Board(
        "seatsurge-red", "SeatSurge · Service RED", "Rate, errors and duration per route of one service."
    )
    b.variable("service", "label_values(http_server_request_duration_seconds_count, job)", "Service")
    sel = 'job="$service",route!="unmatched"'
    b.row("Rate")
    b.timeseries(
        "Requests / s by route",
        (
            f"sum by (method, route) (rate(http_server_request_duration_seconds_count{{{sel}}}[1m]))",
            "{{method}} {{route}}",
        ),
        unit="reqps",
        w=24,
    )
    b.row("Errors")
    b.timeseries(
        "5xx ratio by route",
        (
            f'(sum by (method, route) (rate(http_server_request_duration_seconds_count{{{sel},status=~"5.."}}[1m]))'
            f" or sum by (method, route) (rate(http_server_request_duration_seconds_count{{{sel}}}[1m])) * 0)"
            f" / sum by (method, route) (rate(http_server_request_duration_seconds_count{{{sel}}}[1m]))",
            "{{method}} {{route}}",
        ),
        unit="percentunit",
    )
    b.timeseries(
        "Responses / s by status",
        (
            'sum by (status) (rate(http_server_request_duration_seconds_count{job="$service"}[1m]))',
            "{{status}}",
        ),
        unit="reqps",
        stack=True,
    )
    b.row("Duration")
    for q in ("0.5", "0.95", "0.99"):
        b.timeseries(
            f"p{int(float(q) * 100)} by route",
            (
                f"histogram_quantile({q}, sum by (le, method, route) "
                f"(rate(http_server_request_duration_seconds_bucket{{{sel}}}[1m])))",
                "{{method}} {{route}}",
            ),
            unit="s",
            w=8,
        )
    b.row("Logs")
    b.logs("Errors and warnings", '{service="$service"} | json | level=~"WARNING|ERROR|CRITICAL"')
    return b


def funnel() -> Board:
    b = Board(
        "seatsurge-funnel",
        "SeatSurge · Booking funnel",
        "Holds → bookings → confirmed / failed / expired, and why requests are turned away.",
        time_from="now-6h",
    )
    b.row("Funnel over the selected range")
    b.stat("Hold attempts", "sum(increase(seat_hold_requests_total[$__range]))", w=4)
    b.stat("Holds created", 'sum(increase(seat_hold_requests_total{result="created"}[$__range]))', w=4)
    b.stat("Bookings", "sum(increase(bookings_created_total[$__range]))", w=4)
    b.stat("Confirmed", "sum(increase(bookings_confirmed_total[$__range]))", w=4)
    b.stat("Failed", "sum(increase(bookings_failed_total[$__range]))", w=4, thresholds=[(None, "orange")])
    b.stat("Expired", "sum(increase(bookings_expired_total[$__range]))", w=4, thresholds=[(None, "blue")])
    b.stat(
        "Hold → booking",
        'sum(increase(bookings_created_total[$__range])) / sum(increase(seat_hold_requests_total{result="created"}[$__range]))',
        unit="percentunit",
        w=8,
    )
    b.stat(
        "Booking → confirmed",
        "sum(increase(bookings_confirmed_total[$__range])) / sum(increase(bookings_created_total[$__range]))",
        unit="percentunit",
        w=8,
    )
    b.stat(
        "Hold attempts that lost the race",
        "sum(increase(seat_hold_conflicts_total[$__range])) / sum(increase(seat_hold_requests_total[$__range]))",
        unit="percentunit",
        w=8,
    )
    b.row("Over time")
    b.timeseries(
        "Funnel / s",
        ('sum(rate(seat_hold_requests_total{result="created"}[1m]))', "holds"),
        ("sum(rate(bookings_created_total[1m]))", "bookings"),
        ("sum(rate(bookings_confirmed_total[1m]))", "confirmed"),
        ("sum(rate(bookings_failed_total[1m]))", "failed"),
        ("sum(rate(bookings_expired_total[1m]))", "expired"),
        unit="ops",
        w=24,
    )
    b.timeseries(
        "Hold attempts / s by result",
        ("sum by (result) (rate(seat_hold_requests_total[1m]))", "{{result}}"),
        unit="ops",
        stack=True,
    )
    b.timeseries(
        "Confirmations refused / s by reason",
        ("sum by (reason) (rate(booking_rejections_total[1m]))", "{{reason}}"),
        ("sum(rate(booking_idempotent_replays_total[1m]))", "idempotent replay (not an error)"),
        unit="ops",
    )
    return b


def flash_sale() -> Board:
    b = Board(
        "seatsurge-flash-sale",
        "SeatSurge · Flash sale (live)",
        "Watch a sale as it happens: 5 s refresh, last 15 minutes.",
        refresh="5s",
        time_from="now-15m",
    )
    b.row("Right now")
    b.stat("Booking replicas", 'count(up{job="booking"} == 1)', w=4)
    b.stat("Holds / s", 'sum(rate(seat_hold_requests_total{result="created"}[30s]))', unit="ops", w=4)
    b.stat("Lost races / s", "sum(rate(seat_hold_conflicts_total[30s]))", unit="ops", w=4)
    b.stat("Bookings / s", "sum(rate(bookings_created_total[30s]))", unit="ops", w=4)
    b.stat(
        "p95 confirm",
        p95(BOOKING_CONFIRM, "30s"),
        unit="s",
        w=4,
        thresholds=[(None, "green"), (0.3, "orange"), (0.5, "red")],
    )
    b.stat(
        "5xx / s",
        'sum(rate(http_server_request_duration_seconds_count{status=~"5.."}[30s])) or vector(0)',
        unit="reqps",
        w=4,
        thresholds=[(None, "green"), (0.01, "red")],
    )
    b.row("Contention")
    b.timeseries(
        "Hold attempts / s by result",
        ("sum by (result) (rate(seat_hold_requests_total[15s]))", "{{result}}"),
        unit="ops",
        stack=True,
    )
    b.timeseries(
        "Latency p95: hold vs confirm",
        (p95(HOLDS, "15s"), "POST /holds"),
        (p95(BOOKING_CONFIRM, "15s"), "POST /bookings"),
        unit="s",
    )
    b.timeseries(
        "Requests / s per booking replica",
        (
            'sum by (instance) (rate(http_server_request_duration_seconds_count{job="booking"}[15s]))',
            "{{instance}}",
        ),
        unit="reqps",
    )
    b.timeseries(
        "Availability cache",
        (
            'sum(rate(http_server_request_duration_seconds_count{job="booking",route="/shows/{show_id}/availability"}[15s]))',
            "availability reads / s",
        ),
        unit="reqps",
    )
    b.row("Downstream")
    b.timeseries(
        "Outbox lag and queue depth",
        ("max(outbox_lag_seconds)", "outbox lag (s)"),
        ('max(rabbitmq_detailed_queue_messages{queue="worker.booking-created"})', "worker queue (messages)"),
        w=12,
    )
    b.timeseries(
        "Payment lag p95 (booking → final status)",
        ("histogram_quantile(0.95, sum by (le) (rate(booking_payment_lag_seconds_bucket[30s])))", "p95"),
        unit="s",
        w=12,
    )
    return b


def queue_worker() -> Board:
    b = Board(
        "seatsurge-queue",
        "SeatSurge · Queue & worker",
        "Outbox relay, RabbitMQ queues and the payment worker.",
    )
    b.row("Queues")
    b.timeseries(
        "Messages by queue",
        ('max by (queue) (rabbitmq_detailed_queue_messages{queue=~"worker.*"})', "{{queue}}"),
        w=12,
    )
    b.timeseries(
        "Outbox",
        ("sum(rate(outbox_published_total[1m]))", "published / s"),
        ("sum(rate(outbox_publish_errors_total[1m]))", "failed batches / s"),
        ("max(outbox_lag_seconds)", "lag (s)"),
        w=12,
    )
    b.row("Worker")
    b.timeseries(
        "Messages / s by outcome",
        ("sum by (outcome) (rate(worker_messages_total[1m]))", "{{outcome}}"),
        unit="ops",
        stack=True,
    )
    b.timeseries(
        "Payment call duration p95 by result",
        (
            "histogram_quantile(0.95, sum by (le, result) (rate(payment_duration_seconds_bucket[1m])))",
            "{{result}}",
        ),
        unit="s",
    )
    b.timeseries(
        "Payment lag (booking → final status)",
        ("histogram_quantile(0.5, sum by (le) (rate(booking_payment_lag_seconds_bucket[1m])))", "p50"),
        ("histogram_quantile(0.95, sum by (le) (rate(booking_payment_lag_seconds_bucket[1m])))", "p95"),
        unit="s",
    )
    b.timeseries(
        "Final statuses / s",
        ("sum(rate(bookings_confirmed_total[1m]))", "confirmed"),
        ("sum(rate(bookings_failed_total[1m]))", "failed"),
        ("sum(rate(bookings_expired_total[1m]))", "expired"),
        unit="ops",
    )
    b.row("Logs")
    b.logs(
        "Worker and relay warnings",
        '{service=~"worker|booking-relay"} | json | level=~"WARNING|ERROR|CRITICAL"',
    )
    return b


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for board in (platform(), red(), funnel(), flash_sale(), queue_worker()):
        path = OUT / f"{board.uid}.json"
        path.write_text(json.dumps(board.json(), indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(OUT.parents[3])} ({len(board.panels)} panels)")


if __name__ == "__main__":
    main()
