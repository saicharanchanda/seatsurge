import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { CalendarDays, Clock, Film, Languages, MapPin, Mic, Music, Trophy } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router";
import { PageTitle } from "@/components/Layout";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Alert, Badge, Spinner } from "@/components/ui/feedback";
import { Input, Label, Select } from "@/components/ui/input";
import { api, errorMessage } from "@/lib/api";
import { clock, minutes, rupees, showDay, showTime } from "@/lib/format";
import {
  EVENT_CATEGORIES,
  type EventCategory,
  type EventDetail,
  type EventSummary,
  type Page,
  type ShowSummary,
} from "@/lib/types";
import { cn } from "@/lib/utils";

const ICONS: Record<EventCategory, typeof Film> = {
  movie: Film,
  comedy: Mic,
  concert: Music,
  sports: Trophy,
};
const TINTS: Record<EventCategory, string> = {
  movie: "from-violet-500/25 to-fuchsia-500/10",
  comedy: "from-amber-500/25 to-orange-500/10",
  concert: "from-sky-500/25 to-indigo-500/10",
  sports: "from-emerald-500/25 to-teal-500/10",
};
const FILTERS = ["city", "category", "language", "date_from", "date_to"] as const;
const PAGE_SIZE = 12;

export function EventsPage() {
  const [params, setParams] = useSearchParams();
  const city = params.get("city") ?? "Hyderabad";
  const page = Number(params.get("page") ?? "1") || 1;
  const query = new URLSearchParams({ city, size: String(PAGE_SIZE), page: String(page) });
  for (const key of FILTERS.slice(1)) {
    const value = params.get(key);
    if (value) query.set(key, value);
  }

  const events = useQuery({
    queryKey: ["events", query.toString()],
    queryFn: ({ signal }) => api<Page<EventSummary>>("GET", `/catalog/events?${query}`, { signal }),
    placeholderData: keepPreviousData,
  });

  function update(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    next.delete("page");
    setParams(next, { replace: true });
  }

  const pages = events.data ? Math.max(1, Math.ceil(events.data.total / PAGE_SIZE)) : 1;

  return (
    <>
      <section className="mb-8 rounded-2xl bg-gradient-to-br from-primary/15 via-primary/5 to-transparent p-6 sm:p-10">
        <h1 className="max-w-2xl text-3xl font-bold tracking-tight sm:text-4xl">
          Grab the best seats in {city}, <span className="text-primary">before everyone else does.</span>
        </h1>
        <p className="mt-3 max-w-xl text-muted-foreground">
          Movies, stand-up, concerts and matches. Seats are held for you for 5 minutes while you check out.
        </p>
      </section>

      <form
        className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-5"
        onSubmit={(e) => e.preventDefault()}
        aria-label="Filter events"
      >
        <div className="space-y-1.5">
          <Label htmlFor="city">City</Label>
          <Input id="city" defaultValue={city} onBlur={(e) => update("city", e.target.value.trim())} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="category">Category</Label>
          <Select
            id="category"
            value={params.get("category") ?? ""}
            onChange={(e) => update("category", e.target.value)}
          >
            <option value="">All</option>
            {EVENT_CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c[0]?.toUpperCase() + c.slice(1)}
              </option>
            ))}
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="language">Language</Label>
          <Select
            id="language"
            value={params.get("language") ?? ""}
            onChange={(e) => update("language", e.target.value)}
          >
            <option value="">Any</option>
            {["Telugu", "Hindi", "English", "Tamil"].map((l) => (
              <option key={l}>{l}</option>
            ))}
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="date_from">From</Label>
          <Input
            id="date_from"
            type="date"
            value={params.get("date_from") ?? ""}
            onChange={(e) => update("date_from", e.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="date_to">To</Label>
          <Input
            id="date_to"
            type="date"
            value={params.get("date_to") ?? ""}
            onChange={(e) => update("date_to", e.target.value)}
          />
        </div>
      </form>

      {events.isPending && <Spinner label="Loading events" />}
      {events.isError && <Alert title="Couldn't load events">{errorMessage(events.error)}</Alert>}
      {events.data && events.data.items.length === 0 && (
        <Alert kind="info" title="No upcoming events match these filters." />
      )}
      {events.data && events.data.items.length > 0 && (
        <>
          <p className="mb-3 text-sm text-muted-foreground">{events.data.total} upcoming events</p>
          <ul className={cn("grid gap-4 sm:grid-cols-2 lg:grid-cols-3", events.isFetching && "opacity-70")}>
            {events.data.items.map((event) => (
              <li key={event.id}>
                <EventCard event={event} />
              </li>
            ))}
          </ul>
          {pages > 1 && (
            <nav className="mt-6 flex items-center justify-center gap-2" aria-label="Pagination">
              <Button
                variant="outline"
                size="sm"
                disabled={page <= 1}
                onClick={() => update("page", String(page - 1))}
              >
                Previous
              </Button>
              <span className="text-sm text-muted-foreground">
                Page {page} of {pages}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={page >= pages}
                onClick={() => {
                  const next = new URLSearchParams(params);
                  next.set("page", String(page + 1));
                  setParams(next);
                }}
              >
                Next
              </Button>
            </nav>
          )}
        </>
      )}
    </>
  );
}

function EventCard({ event }: { event: EventSummary }) {
  const Icon = ICONS[event.category];
  return (
    <Link to={`/events/${event.id}`} className="group block h-full">
      <Card className="h-full overflow-hidden transition-shadow group-hover:shadow-md">
        <div className={cn("flex h-28 items-end bg-gradient-to-br p-4", TINTS[event.category])}>
          <Icon className="size-9 text-foreground/70" aria-hidden />
        </div>
        <div className="space-y-2 p-4">
          <h2 className="leading-snug font-semibold group-hover:text-primary">{event.title}</h2>
          <div className="flex flex-wrap gap-2 text-xs">
            <Badge variant="secondary">{event.category}</Badge>
            <Badge variant="outline">{event.language}</Badge>
            <Badge variant="outline">{minutes(event.duration_min)}</Badge>
          </div>
          <p className="flex items-center gap-1.5 text-sm text-muted-foreground">
            <CalendarDays className="size-4" aria-hidden /> Next: {showTime(event.next_show_at)}
          </p>
        </div>
      </Card>
    </Link>
  );
}

export function EventPage() {
  const { eventId = "" } = useParams();
  const event = useQuery({
    queryKey: ["event", eventId],
    queryFn: ({ signal }) => api<EventDetail>("GET", `/catalog/events/${eventId}`, { signal }),
  });
  if (event.isPending) return <Spinner label="Loading event" />;
  if (event.isError) return <Alert title="Couldn't load this event">{errorMessage(event.error)}</Alert>;
  const e = event.data;

  const byDay = new Map<string, ShowSummary[]>();
  for (const show of e.upcoming_shows) {
    const day = showDay(show.starts_at);
    byDay.set(day, [...(byDay.get(day) ?? []), show]);
  }

  return (
    <>
      <PageTitle title={e.title} />
      <div className="mb-6 flex flex-wrap gap-4 text-sm text-muted-foreground">
        <span className="inline-flex items-center gap-1.5">
          <Clock className="size-4" /> {minutes(e.duration_min)}
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Languages className="size-4" /> {e.language}
        </span>
        <Badge variant="secondary">{e.category}</Badge>
      </div>
      {e.description && <p className="mb-8 max-w-3xl text-muted-foreground">{e.description}</p>}
      <h2 className="mb-3 text-lg font-semibold">Shows</h2>
      {e.upcoming_shows.length === 0 && <Alert kind="info" title="No upcoming shows." />}
      <div className="space-y-6">
        {[...byDay.entries()].map(([day, shows]) => (
          <section key={day}>
            <h3 className="mb-2 text-sm font-medium text-muted-foreground">{day}</h3>
            <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {shows.map((show) => {
                const from = Math.min(...Object.values(show.price_by_category));
                return (
                  <li key={show.id}>
                    <Link
                      to={`/shows/${show.id}`}
                      className="flex items-center justify-between gap-3 rounded-lg border bg-card p-4 transition-colors hover:border-primary"
                    >
                      <div>
                        <p className="text-lg font-semibold">{clock(show.starts_at)}</p>
                        <p className="flex items-center gap-1 text-sm text-muted-foreground">
                          <MapPin className="size-3.5" /> {show.venue.name}
                        </p>
                      </div>
                      <span className="text-sm text-muted-foreground">from {rupees(from)}</span>
                    </Link>
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
      </div>
    </>
  );
}
