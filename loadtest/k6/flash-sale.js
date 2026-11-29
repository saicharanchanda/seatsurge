// Flash sale: 1,000 logged-in fans, one show with 100 seats, all arriving within 10 seconds.
//
//   make loadtest            (one booking replica)
//   make loadtest replicas=3 (three booking replicas behind Traefik)
//
// Every virtual user owns one session (created by `python -m app.cli loadtest-sessions`, see
// scripts/loadtest.sh). Each iteration it reads the show's availability, picks 1–2 free seats at random,
// tries to hold them and, if it wins, confirms the booking with an Idempotency-Key. A user who has booked,
// or who sees the show sold out, stops trying. 409 (someone else was faster) and 429 (rate limited) are
// expected answers in a flash sale, so they don't count as failed requests.
//
// Afterwards scripts/loadtest.sh proves with SQL that no seat was sold twice.

import { check, sleep } from "k6";
import http from "k6/http";
import { Counter, Trend } from "k6/metrics";
import exec from "k6/execution";
import { SharedArray } from "k6/data";

const BASE = __ENV.BASE_URL || "http://traefik:8080";
const SHOW_ID = __ENV.SHOW_ID;
const LABEL = __ENV.LABEL || "run";
const VUS = Number(__ENV.VUS || 1000);
// One copy shared by all VUs (a plain JSON.parse would copy it into each of the 1,000 VU runtimes).
const sessions = new SharedArray("sessions", () => JSON.parse(open("/scripts/.sessions.json")));

export const options = {
  scenarios: {
    flash_sale: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: "10s", target: VUS }, // everyone arrives within 10 s
        { duration: "20s", target: VUS }, // keep trying until sold out
      ],
      gracefulRampDown: "5s",
    },
  },
  thresholds: {
    // Only unexpected answers count as failures (see setResponseCallback below).
    http_req_failed: ["rate<0.01"],
    "http_req_duration{name:POST /bookings}": ["p(95)<500"],
  },
  summaryTrendStats: ["avg", "med", "p(90)", "p(95)", "p(99)", "max"],
};

http.setResponseCallback(http.expectedStatuses({ min: 200, max: 299 }, 409, 429));

const holdsWon = new Counter("holds_won");
const holdsLost = new Counter("holds_lost");
const holdsRateLimited = new Counter("holds_rate_limited");
const bookingsCreated = new Counter("bookings_created");
const bookingsRejected = new Counter("bookings_rejected");
const soldOutSeen = new Counter("sold_out_seen");
const seatsBooked = new Counter("seats_booked");
const holdLatency = new Trend("hold_latency", true);
const confirmLatency = new Trend("confirm_latency", true);

export function setup() {
  if (!SHOW_ID) throw new Error("SHOW_ID is required");
  if (sessions.length < VUS) throw new Error(`need ${VUS} sessions, got ${sessions.length}`);
  const show = http.get(`${BASE}/api/catalog/shows/${SHOW_ID}`, { tags: { name: "GET /shows/{id}" } });
  if (show.status !== 200) throw new Error(`show ${SHOW_ID}: HTTP ${show.status}`);
  return { seats: show.json("seats").map((s) => s.id) };
}

// Per-VU state (each VU is its own JS runtime).
let done = false;

function pick(free, n) {
  const chosen = [];
  const pool = free.slice();
  while (chosen.length < n && pool.length) {
    chosen.push(pool.splice(Math.floor(Math.random() * pool.length), 1)[0]);
  }
  return chosen;
}

export default function (data) {
  if (done) {
    sleep(1);
    return;
  }
  const session = sessions[exec.vu.idInTest - 1];
  const headers = { Cookie: `sid=${session.sid}`, "X-CSRF-Token": session.csrf, "Content-Type": "application/json" };

  const avail = http.get(`${BASE}/api/booking/shows/${SHOW_ID}/availability`, {
    tags: { name: "GET /availability" },
  });
  if (avail.status !== 200) {
    sleep(0.5);
    return;
  }
  const booked = avail.json("booked");
  if (booked.length >= data.seats.length) {
    soldOutSeen.add(1); // really sold out: stop
    done = true;
    return;
  }
  const taken = new Set([...booked, ...avail.json("held")]);
  const free = data.seats.filter((id) => !taken.has(id));
  if (free.length === 0) {
    // Everything is held but not sold: holds expire or fail payment, so a real fan waits and retries.
    sleep(1);
    return;
  }

  const seatIds = pick(free, Math.random() < 0.7 ? 1 : 2);
  const hold = http.post(`${BASE}/api/booking/holds`, JSON.stringify({ show_id: SHOW_ID, seat_ids: seatIds }), {
    headers,
    tags: { name: "POST /holds" },
  });
  holdLatency.add(hold.timings.duration);
  if (hold.status === 409) {
    holdsLost.add(1);
    sleep(Math.random() * 0.5);
    return;
  }
  if (hold.status === 429) {
    holdsRateLimited.add(1);
    sleep(1);
    return;
  }
  if (!check(hold, { "hold created": (r) => r.status === 201 })) {
    sleep(1);
    return;
  }
  holdsWon.add(1);

  const booking = http.post(`${BASE}/api/booking/bookings`, JSON.stringify({ hold_id: hold.json("hold_id") }), {
    // Unique per show, user and attempt: the load-test users are reused across runs, and a key reused
    // with a different body is (correctly) refused with 409 idempotency_key_reused.
    headers: { ...headers, "Idempotency-Key": `k6-${SHOW_ID}-${exec.vu.idInTest}-${exec.vu.iterationInScenario}` },
    tags: { name: "POST /bookings" },
  });
  confirmLatency.add(booking.timings.duration);
  if (check(booking, { "booking created": (r) => r.status === 201 })) {
    bookingsCreated.add(1);
    seatsBooked.add(seatIds.length);
    done = true;
  } else {
    bookingsRejected.add(1);
  }
}

export function handleSummary(data) {
  const m = (name, stat) => {
    const metric = data.metrics[name];
    if (!metric) return 0;
    return stat in metric.values ? metric.values[stat] : 0;
  };
  const summary = {
    label: LABEL,
    show_id: SHOW_ID,
    vus: VUS,
    duration_s: data.state.testRunDurationMs / 1000,
    requests: m("http_reqs", "count"),
    rps: m("http_reqs", "rate"),
    failed_rate: m("http_req_failed", "rate"),
    p95_ms: {
      all: m("http_req_duration", "p(95)"),
      hold: m("hold_latency", "p(95)"),
      confirm: m("confirm_latency", "p(95)"),
    },
    p99_ms: { hold: m("hold_latency", "p(99)"), confirm: m("confirm_latency", "p(99)") },
    holds_won: m("holds_won", "count"),
    holds_lost: m("holds_lost", "count"),
    holds_rate_limited: m("holds_rate_limited", "count"),
    bookings_created: m("bookings_created", "count"),
    bookings_rejected: m("bookings_rejected", "count"),
    seats_booked: m("seats_booked", "count"),
    sold_out_seen_by_vus: m("sold_out_seen", "count"),
    thresholds_ok: Object.values(data.metrics).every((x) => !x.thresholds || Object.values(x.thresholds).every((t) => t.ok)),
  };
  return {
    stdout: `\n${JSON.stringify(summary, null, 2)}\n`,
    [`/results/flash-sale-${LABEL}.json`]: JSON.stringify(summary, null, 2),
  };
}
