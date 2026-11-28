import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, Clock, MapPin, TicketCheck, XCircle } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { PageTitle } from "@/components/Layout";
import { SeatLegend, SeatMap } from "@/components/SeatMap";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Alert, Badge, Spinner } from "@/components/ui/feedback";
import { ApiError, api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { idempotencyKeyFor } from "@/lib/helpers";
import { countdown, rupees, showTime } from "@/lib/format";
import type { Availability, Booking, BookingStatus, Hold, Page, ShowDetail } from "@/lib/types";

const MAX_SEATS = 10;

function useShow(showId: string) {
  return useQuery({
    queryKey: ["show", showId],
    queryFn: ({ signal }) => api<ShowDetail>("GET", `/catalog/shows/${showId}`, { signal }),
    enabled: !!showId,
  });
}

// --- show page: seat map ----------------------------------------------------------------

export function ShowPage() {
  const { showId = "" } = useParams();
  const { user } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const show = useShow(showId);
  const availability = useQuery({
    queryKey: ["availability", showId],
    queryFn: ({ signal }) => api<Availability>("GET", `/booking/shows/${showId}/availability`, { signal }),
    refetchInterval: 3000, // seats come and go during a sale; the API caches this for ~1 s
  });
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [notice, setNotice] = useState<string | null>(null);

  const booked = useMemo(() => new Set(availability.data?.booked), [availability.data]);
  const held = useMemo(() => new Set(availability.data?.held), [availability.data]);

  // Someone else took a seat you had selected: leave it out of the selection and say so.
  const taken = useMemo(
    () => [...picked].filter((id) => booked.has(id) || held.has(id)),
    [picked, booked, held],
  );
  const selected = useMemo(() => new Set([...picked].filter((id) => !taken.includes(id))), [picked, taken]);
  const takenNotice = taken.length
    ? `${taken.length === 1 ? "A seat you picked was" : `${taken.length} seats you picked were`} just taken.`
    : null;

  const hold = useMutation({
    mutationFn: () =>
      api<Hold>("POST", "/booking/holds", { body: { show_id: showId, seat_ids: [...selected] } }),
    onSuccess: (h) => navigate(`/checkout/${h.hold_id}`),
    onError: (err) => {
      if (err instanceof ApiError && err.code === "hold_exists") {
        const existing = err.details[0]?.message;
        if (existing) navigate(`/checkout/${existing}`);
        return;
      }
      if (err instanceof ApiError && err.code === "seats_unavailable") {
        const unavailable = new Set(err.details.map((d) => d.message));
        setPicked((current) => new Set([...current].filter((id) => !unavailable.has(id))));
        void queryClient.invalidateQueries({ queryKey: ["availability", showId] });
      }
      setNotice(errorMessage(err));
    },
  });

  // Wait for availability too: before it arrives every seat would look free and clickable.
  if (show.isPending || availability.isPending) return <Spinner label="Loading seats" />;
  if (show.isError) return <Alert title="Couldn't load this show">{errorMessage(show.error)}</Alert>;
  if (availability.isError) {
    return <Alert title="Couldn't load seat availability">{errorMessage(availability.error)}</Alert>;
  }
  const s = show.data;
  const prices = s.price_by_category;
  const total = s.seats
    .filter((seat) => selected.has(seat.id))
    .reduce((sum, seat) => sum + (prices[seat.category] ?? 0), 0);
  const free = s.seat_count - booked.size - held.size;
  const onSale = s.status === "scheduled" && new Date(s.starts_at) > new Date();

  function toggle(id: string) {
    setNotice(null);
    setPicked(() => {
      const next = new Set(selected);
      if (next.has(id)) next.delete(id);
      else if (next.size < MAX_SEATS) next.add(id);
      return next;
    });
  }

  return (
    <>
      <Link
        to={`/events/${s.event.id}`}
        className="mb-3 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4" /> {s.event.title}
      </Link>
      <PageTitle title={s.event.title}>
        <Badge variant={free > 0 ? "success" : "destructive"}>
          {free > 0 ? `${free} seats left` : "Sold out"}
        </Badge>
      </PageTitle>
      <p className="-mt-4 mb-6 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted-foreground">
        <span className="inline-flex items-center gap-1">
          <Clock className="size-4" /> {showTime(s.starts_at)}
        </span>
        <span className="inline-flex items-center gap-1">
          <MapPin className="size-4" /> {s.venue.name}, {s.venue.city}
        </span>
      </p>

      {!onSale && <Alert title="This show is not on sale." />}
      <div className="grid gap-6 lg:grid-cols-[1fr_300px]">
        <Card className="p-4">
          <SeatMap
            seats={s.seats}
            prices={prices}
            booked={booked}
            held={held}
            selected={selected}
            onToggle={onSale ? toggle : undefined}
            maxSelected={MAX_SEATS}
          />
          <div className="mt-4 border-t pt-4">
            <SeatLegend prices={prices} />
          </div>
        </Card>
        <Card className="h-fit lg:sticky lg:top-20">
          <CardHeader>
            <CardTitle>Your seats</CardTitle>
            <CardDescription>
              Pick up to {MAX_SEATS}. We hold them for 5 minutes while you pay.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {selected.size === 0 ? (
              <p className="text-sm text-muted-foreground">Tap seats on the map to select them.</p>
            ) : (
              <ul className="flex flex-wrap gap-1.5">
                {s.seats
                  .filter((seat) => selected.has(seat.id))
                  .map((seat) => (
                    <li key={seat.id}>
                      <Badge variant="default">
                        {seat.row}
                        {seat.number}
                      </Badge>
                    </li>
                  ))}
              </ul>
            )}
            {(notice ?? takenNotice) && <Alert title={notice ?? takenNotice ?? ""} />}
            <div className="flex items-baseline justify-between">
              <span className="text-sm text-muted-foreground">Total</span>
              <span className="text-xl font-semibold">{rupees(total)}</span>
            </div>
            <Button
              size="lg"
              className="w-full"
              disabled={!onSale || selected.size === 0 || hold.isPending}
              onClick={() =>
                user ? hold.mutate() : navigate(`/login?next=${encodeURIComponent(`/shows/${showId}`)}`)
              }
            >
              {hold.isPending
                ? "Holding…"
                : user
                  ? `Hold ${selected.size || ""} seat${selected.size === 1 ? "" : "s"}`
                  : "Log in to book"}
            </Button>
          </CardContent>
        </Card>
      </div>
    </>
  );
}

// --- checkout: hold countdown + confirm ---------------------------------------------------

function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

export function CheckoutPage() {
  const { holdId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const now = useNow();
  const hold = useQuery({
    queryKey: ["hold", holdId],
    queryFn: ({ signal }) => api<Hold>("GET", `/booking/holds/${holdId}`, { signal }),
    retry: false,
  });
  const show = useShow(hold.data?.show_id ?? "");

  const confirm = useMutation({
    mutationFn: () =>
      api<Booking>("POST", "/booking/bookings", {
        body: { hold_id: holdId },
        headers: { "Idempotency-Key": idempotencyKeyFor(holdId) },
      }),
    onSuccess: (booking) => {
      queryClient.setQueryData(["booking", booking.id], booking);
      void queryClient.invalidateQueries({ queryKey: ["bookings"] });
      navigate(`/bookings/${booking.id}`, { replace: true });
    },
  });
  const release = useMutation({
    mutationFn: () => api<undefined>("DELETE", `/booking/holds/${holdId}`),
    onSettled: () => navigate(hold.data ? `/shows/${hold.data.show_id}` : "/", { replace: true }),
  });

  if (hold.isPending) return <Spinner label="Loading your hold" />;
  if (hold.isError) {
    return (
      <div className="mx-auto max-w-lg space-y-4">
        <PageTitle title="Checkout" />
        <Alert title="This hold has expired or doesn't exist.">
          Seats are held for 5 minutes. Pick them again to continue.
        </Alert>
        <Button variant="outline" onClick={() => navigate("/")}>
          Browse events
        </Button>
      </div>
    );
  }
  const h = hold.data;
  const left = (new Date(h.expires_at).getTime() - now) / 1000;
  const expired = left <= 0;
  const seats = show.data?.seats.filter((seat) => h.seat_ids.includes(seat.id)) ?? [];
  const prices = show.data?.price_by_category ?? {};
  const total = seats.reduce((sum, seat) => sum + (prices[seat.category] ?? 0), 0);

  return (
    <div className="mx-auto max-w-lg">
      <PageTitle title="Checkout" />
      <Card>
        <CardHeader>
          <div className="flex items-center justify-between gap-3">
            <CardTitle>{show.data?.event.title ?? "Your seats"}</CardTitle>
            <Badge
              variant={left < 60 ? "destructive" : "warning"}
              aria-live="polite"
              data-testid="hold-countdown"
            >
              <Clock className="size-3.5" /> {expired ? "Expired" : countdown(left)}
            </Badge>
          </div>
          {show.data && (
            <CardDescription>
              {showTime(show.data.starts_at)} · {show.data.venue.name}
            </CardDescription>
          )}
        </CardHeader>
        <CardContent className="space-y-4">
          <ul className="divide-y rounded-md border">
            {seats.map((seat) => (
              <li key={seat.id} className="flex justify-between px-3 py-2 text-sm">
                <span>
                  {seat.section} · {seat.row}
                  {seat.number} <span className="text-muted-foreground">({seat.category})</span>
                </span>
                <span>{rupees(prices[seat.category] ?? 0)}</span>
              </li>
            ))}
          </ul>
          <div className="flex items-baseline justify-between">
            <span className="text-sm text-muted-foreground">Total</span>
            <span className="text-2xl font-semibold">{rupees(total)}</span>
          </div>
          {confirm.isError && <Alert title={errorMessage(confirm.error)} />}
          {expired && <Alert title="Your hold expired. The seats may have been taken by someone else." />}
          <Button
            size="lg"
            className="w-full"
            disabled={expired || confirm.isPending}
            onClick={() => confirm.mutate()}
          >
            {confirm.isPending ? "Booking…" : `Pay ${rupees(total)}`}
          </Button>
          <Button
            variant="ghost"
            className="w-full"
            disabled={release.isPending}
            onClick={() => release.mutate()}
          >
            Release seats
          </Button>
          <p className="text-center text-xs text-muted-foreground">Payment is simulated. No card needed.</p>
        </CardContent>
      </Card>
    </div>
  );
}

// --- booking status + my bookings -----------------------------------------------------------

const STATUS: Record<
  BookingStatus,
  { label: string; variant: "warning" | "success" | "destructive" | "secondary" }
> = {
  PENDING_PAYMENT: { label: "Processing payment", variant: "warning" },
  CONFIRMED: { label: "Confirmed", variant: "success" },
  FAILED: { label: "Payment failed", variant: "destructive" },
  EXPIRED: { label: "Expired", variant: "secondary" },
};

export function StatusBadge({ status }: { status: BookingStatus }) {
  return (
    <Badge variant={STATUS[status].variant} data-status={status}>
      {STATUS[status].label}
    </Badge>
  );
}

export function BookingPage() {
  const { bookingId = "" } = useParams();
  const booking = useQuery({
    queryKey: ["booking", bookingId],
    queryFn: ({ signal }) => api<Booking>("GET", `/booking/bookings/${bookingId}`, { signal }),
    // Poll until the worker has processed the payment.
    refetchInterval: (q) => (q.state.data?.status === "PENDING_PAYMENT" ? 1500 : false),
  });
  const show = useShow(booking.data?.show_id ?? "");
  if (booking.isPending) return <Spinner label="Loading booking" />;
  if (booking.isError) return <Alert title="Couldn't load this booking">{errorMessage(booking.error)}</Alert>;
  const b = booking.data;

  return (
    <div className="mx-auto max-w-lg">
      <PageTitle title="Your booking">
        <StatusBadge status={b.status} />
      </PageTitle>
      <Card>
        <CardHeader>
          <CardTitle>{show.data?.event.title ?? "Booking"}</CardTitle>
          {show.data && (
            <CardDescription>
              {showTime(show.data.starts_at)} · {show.data.venue.name}
            </CardDescription>
          )}
        </CardHeader>
        <CardContent className="space-y-4">
          {b.status === "PENDING_PAYMENT" && (
            <Alert kind="info" title="Processing your payment…">
              This usually takes a second or two.
            </Alert>
          )}
          {b.status === "FAILED" && (
            <Alert title="The payment was declined.">
              Your seats have been released. You can try booking again.
            </Alert>
          )}
          {b.status === "EXPIRED" && <Alert title="This booking expired before payment completed." />}
          {b.status === "CONFIRMED" && b.ticket && (
            <div className="rounded-lg border-2 border-dashed border-success/50 bg-success/5 p-4 text-center">
              <CheckCircle2 className="mx-auto mb-2 size-8 text-success" />
              <p className="text-sm text-muted-foreground">Ticket code</p>
              <p className="font-mono text-2xl font-bold tracking-[0.2em]" data-testid="ticket-code">
                {b.ticket.code}
              </p>
              <p className="mt-2 font-mono text-[10px] break-all text-muted-foreground">
                {b.ticket.qr_payload}
              </p>
            </div>
          )}
          {b.seats.length > 0 && (
            <ul className="divide-y rounded-md border">
              {b.seats.map((seat) => (
                <li key={seat.seat_id} className="flex justify-between px-3 py-2 text-sm">
                  <span>{seat.label}</span>
                  <span>{rupees(seat.price_paise)}</span>
                </li>
              ))}
            </ul>
          )}
          <div className="flex items-baseline justify-between">
            <span className="text-sm text-muted-foreground">Total</span>
            <span className="text-xl font-semibold">{rupees(b.amount_paise)}</span>
          </div>
          <Link to="/bookings" className="block text-center text-sm text-primary hover:underline">
            All my bookings
          </Link>
        </CardContent>
      </Card>
    </div>
  );
}

export function MyBookingsPage() {
  const [page, setPage] = useState(1);
  const bookings = useQuery({
    queryKey: ["bookings", page],
    queryFn: ({ signal }) => api<Page<Booking>>("GET", `/booking/bookings?page=${page}&size=20`, { signal }),
    refetchInterval: (q) => (q.state.data?.items.some((b) => b.status === "PENDING_PAYMENT") ? 2000 : false),
  });
  return (
    <>
      <PageTitle title="My bookings" />
      {bookings.isPending && <Spinner label="Loading bookings" />}
      {bookings.isError && <Alert title="Couldn't load your bookings">{errorMessage(bookings.error)}</Alert>}
      {bookings.data?.items.length === 0 && (
        <Alert kind="info" title="No bookings yet.">
          <Link to="/" className="text-primary hover:underline">
            Find something to see
          </Link>
        </Alert>
      )}
      <ul className="space-y-3">
        {bookings.data?.items.map((b) => (
          <li key={b.id}>
            <Link
              to={`/bookings/${b.id}`}
              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-card p-4 transition-colors hover:border-primary"
            >
              <div className="flex items-center gap-3">
                {b.status === "CONFIRMED" ? (
                  <TicketCheck className="size-5 text-success" />
                ) : b.status === "PENDING_PAYMENT" ? (
                  <Clock className="size-5 text-amber-500" />
                ) : (
                  <XCircle className="size-5 text-muted-foreground" />
                )}
                <div>
                  <p className="font-medium">
                    {b.seats.length ? b.seats.map((s) => s.label).join(", ") : "Seats released"}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Booked {showTime(b.created_at)}
                    {b.ticket && (
                      <>
                        {" · "}
                        <span className="font-mono font-semibold text-foreground">{b.ticket.code}</span>
                      </>
                    )}
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-3">
                <span className="font-semibold">{rupees(b.amount_paise)}</span>
                <StatusBadge status={b.status} />
              </div>
            </Link>
          </li>
        ))}
      </ul>
      {bookings.data && bookings.data.total > 20 && (
        <nav className="mt-6 flex justify-center gap-2" aria-label="Pagination">
          <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            Previous
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={page * 20 >= bookings.data.total}
            onClick={() => setPage(page + 1)}
          >
            Next
          </Button>
        </nav>
      )}
    </>
  );
}
