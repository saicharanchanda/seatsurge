# ADR-0007: Observability: what goes where, and how one booking becomes one trace

- Status: Accepted — pending review by Charan
- Date: 2026-11-29

## Context
The standards fix the pipeline: OpenTelemetry SDK in every service → Grafana Alloy → Prometheus, Loki,
Tempo → Grafana. Several details were open: how metrics leave the services, how a trace survives the hop
through the outbox and RabbitMQ, what to label in Loki, and how much of this a 4 GB laptop can run.

## Decisions

1. **Traces: OTel SDK, OTLP/HTTP to Alloy, Alloy → Tempo.** Auto-instrumentation for FastAPI, SQLAlchemy,
   Redis, httpx (booking → catalog) and aio-pika, set up once per process in `libs/common/telemetry.py`.
   `OTEL_ENABLED` is off by default and turned on by `make up-obs`: without a collector the exporter would
   only log connection errors. Sampling is parent-based with `OTEL_SAMPLE_RATIO` (1.0 locally).

2. **Metrics: `prometheus_client` on `/metrics`, scraped by Alloy, remote-written to Prometheus.** Every
   service already exposed `/metrics` (Phase 2). RED metrics come from one histogram in the shared request
   middleware, `http_server_request_duration_seconds{method, route, status}`, where `route` is the route
   *template*, so cardinality stays bounded. Business metrics (holds, bookings, payments, outbox lag) are
   plain counters and histograms. Using the OTel *metrics* SDK as well would mean two metric pipelines for
   no gain. Traefik and RabbitMQ (`/metrics/detailed` per queue) are scraped the same way. Alloy finds
   replicas through Docker DNS (one A record per container), so `--scale booking=3` shows as three instances.

3. **One booking = one trace across the queue.** The confirm request stores its W3C `traceparent` in the
   outbox row's `headers` column. The relay publishes inside a PRODUCER span whose parent is that stored
   context, and aio-pika writes the span into the message headers. The worker continues from the message
   headers in a CONSUMER span. Retries keep the headers, so a retried payment stays in the same trace. The
   trace therefore spans: `POST /bookings` → SQL insert → `booking.created publish` (relay, seconds later)
   → `booking.created process` (worker) → payment → SQL update.

4. **Logs: JSON on stdout, Alloy tails the Docker API, Loki stores.** Labels are only `service`,
   `container` and `level` (low cardinality). `trace_id` and `request_id` are Loki *structured metadata*:
   searchable, not indexed. Grafana links log → trace (derived field on `trace_id`) and trace → logs
   (Tempo `tracesToLogsV2`).

5. **Alerts live in Prometheus** (`deploy/compose/prometheus/rules/`), tested with `promtool test rules`
   (`make obs-check`). Multi-window burn-rate alerts for the booking availability SLO; threshold alerts for
   p95 confirm latency, payment lag, DLQ depth, outbox lag and scrape health. Each links a runbook in
   `docs/runbooks/`. No Alertmanager locally: alerts are visible in Prometheus and Grafana. Routing to a
   pager belongs with the AKS setup.

6. **Dashboards are code**: `scripts/gen_dashboards.py` writes the JSON, which Grafana provisions read-only.

7. **Cost:** the `obs` profile adds ~1.4 GB of memory limits (Alloy 256 MB, Prometheus 384, Loki 256, Tempo
   256, Grafana 256), with 3 days retention for metrics, 72 h for logs and 48 h for traces. Run it only
   when working on observability or a load test.

## Consequences
- With `make up` (no obs) the services run exactly as before; `/metrics` is still there.
- Grafana starts with anonymous Viewer access on `127.0.0.1:3000`. The admin password comes from
  `GRAFANA_ADMIN_PASSWORD` (default `admin`, which Grafana asks you to change). Fine locally, not elsewhere.
- Alloy reads the Docker socket (read-only) for log discovery: acceptable locally (Traefik does the same);
  on AKS this becomes the Alloy DaemonSet reading node logs.
