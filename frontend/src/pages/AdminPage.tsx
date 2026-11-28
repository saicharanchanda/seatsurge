import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { useFieldArray, useForm } from "react-hook-form";
import { Link } from "react-router";
import { z } from "zod";
import { PageTitle } from "@/components/Layout";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Alert } from "@/components/ui/feedback";
import { FieldError, Input, Label, Select } from "@/components/ui/input";
import { api, errorMessage } from "@/lib/api";
import { istToIso } from "@/lib/helpers";
import { EVENT_CATEGORIES, type EventSummary, type Page, type VenueWithSeats } from "@/lib/types";
import { cn } from "@/lib/utils";

type Tab = "venue" | "event" | "show";

export function AdminPage() {
  const [tab, setTab] = useState<Tab>("show");
  const [createdEvents, setCreatedEvents] = useState<{ id: string; title: string }[]>([]);
  return (
    <>
      <PageTitle title="Admin" />
      <div role="tablist" className="mb-6 inline-flex rounded-lg border bg-muted p-1">
        {(["venue", "event", "show"] as const).map((t) => (
          <button
            key={t}
            role="tab"
            aria-selected={tab === t}
            onClick={() => setTab(t)}
            className={cn(
              "cursor-pointer rounded-md px-4 py-1.5 text-sm font-medium capitalize",
              tab === t ? "bg-background shadow-sm" : "text-muted-foreground",
            )}
          >
            New {t}
          </button>
        ))}
      </div>
      <div className="max-w-2xl">
        {tab === "venue" && <VenueForm />}
        {tab === "event" && <EventForm onCreated={(e) => setCreatedEvents((list) => [e, ...list])} />}
        {tab === "show" && <ShowForm createdEvents={createdEvents} />}
      </div>
    </>
  );
}

function Result({ error, success }: { error: unknown; success: string | null }) {
  if (error) return <Alert title={errorMessage(error)} />;
  if (success) return <Alert kind="success" title={success} />;
  return null;
}

// --- venue --------------------------------------------------------------------------------

const rowsPattern = /^[A-Z0-9]{1,3}(\s*,\s*[A-Z0-9]{1,3})*$/;
const venueSchema = z.object({
  name: z.string().trim().min(1, "Required").max(200),
  city: z.string().trim().min(1, "Required").max(100),
  address: z.string().trim().min(1, "Required").max(300),
  sections: z
    .array(
      z.object({
        name: z.string().trim().min(1, "Required").max(50),
        category: z.string().regex(/^[A-Z][A-Z0-9_]{0,29}$/, "Upper-case, e.g. GOLD"),
        rows: z.string().regex(rowsPattern, "Comma-separated row labels, e.g. A, B, C"),
        seats_per_row: z.coerce.number<number>().int().min(1).max(60),
      }),
    )
    .min(1),
});
type VenueValues = z.infer<typeof venueSchema>;

function VenueForm() {
  const queryClient = useQueryClient();
  const [success, setSuccess] = useState<string | null>(null);
  const form = useForm<VenueValues>({
    resolver: zodResolver(venueSchema),
    defaultValues: {
      name: "",
      city: "Hyderabad",
      address: "",
      sections: [
        { name: "Premium", category: "GOLD", rows: "A, B", seats_per_row: 12 },
        { name: "Classic", category: "SILVER", rows: "C, D, E", seats_per_row: 14 },
      ],
    },
  });
  const sections = useFieldArray({ control: form.control, name: "sections" });
  const { errors } = form.formState;
  const create = useMutation({
    mutationFn: (values: VenueValues) =>
      api<{ id: string; seat_count: number }>("POST", "/catalog/admin/venues", {
        body: {
          ...values,
          sections: values.sections.map((s) => ({ ...s, rows: s.rows.split(",").map((r) => r.trim()) })),
        },
      }),
    onSuccess: (venue, values) => {
      setSuccess(`Venue "${values.name}" created with ${venue.seat_count} seats.`);
      void queryClient.invalidateQueries({ queryKey: ["venues"] });
      form.reset();
    },
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>New venue</CardTitle>
        <CardDescription>A venue is one hall with a fixed seat map, in sections of rows.</CardDescription>
      </CardHeader>
      <CardContent>
        <form
          className="space-y-4"
          noValidate
          onSubmit={form.handleSubmit((v) => {
            setSuccess(null);
            create.mutate(v);
          })}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="v-name">Name</Label>
              <Input id="v-name" {...form.register("name")} aria-invalid={!!errors.name} />
              <FieldError message={errors.name?.message} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="v-city">City</Label>
              <Input id="v-city" {...form.register("city")} aria-invalid={!!errors.city} />
              <FieldError message={errors.city?.message} />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="v-address">Address</Label>
            <Input id="v-address" {...form.register("address")} aria-invalid={!!errors.address} />
            <FieldError message={errors.address?.message} />
          </div>
          <fieldset className="space-y-3">
            <legend className="text-sm font-medium">Sections</legend>
            {sections.fields.map((field, i) => (
              <div
                key={field.id}
                className="grid grid-cols-2 gap-2 rounded-md border p-3 sm:grid-cols-[1fr_1fr_1.3fr_0.8fr_auto]"
              >
                <Input
                  aria-label="Section name"
                  placeholder="Name"
                  {...form.register(`sections.${i}.name`)}
                />
                <Input
                  aria-label="Category"
                  placeholder="GOLD"
                  {...form.register(`sections.${i}.category`)}
                />
                <Input aria-label="Rows" placeholder="A, B, C" {...form.register(`sections.${i}.rows`)} />
                <Input
                  aria-label="Seats per row"
                  type="number"
                  min={1}
                  max={60}
                  {...form.register(`sections.${i}.seats_per_row`)}
                />
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label="Remove section"
                  onClick={() => sections.remove(i)}
                  disabled={sections.fields.length === 1}
                >
                  <Trash2 className="size-4" />
                </Button>
                <div className="col-span-full">
                  <FieldError
                    message={
                      errors.sections?.[i]?.category?.message ??
                      errors.sections?.[i]?.rows?.message ??
                      errors.sections?.[i]?.name?.message ??
                      errors.sections?.[i]?.seats_per_row?.message
                    }
                  />
                </div>
              </div>
            ))}
            <Button
              variant="outline"
              size="sm"
              onClick={() => sections.append({ name: "", category: "", rows: "", seats_per_row: 10 })}
            >
              <Plus className="size-4" /> Add section
            </Button>
          </fieldset>
          <Result error={create.error} success={success} />
          <Button type="submit" disabled={create.isPending}>
            {create.isPending ? "Creating…" : "Create venue"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

// --- event --------------------------------------------------------------------------------

const eventSchema = z.object({
  title: z.string().trim().min(1, "Required").max(200),
  category: z.enum(EVENT_CATEGORIES),
  language: z.string().trim().min(1, "Required").max(30),
  duration_min: z.coerce.number<number>().int().min(1).max(1440),
  description: z.string().max(4000),
});
type EventValues = z.infer<typeof eventSchema>;

function EventForm({ onCreated }: { onCreated: (e: { id: string; title: string }) => void }) {
  const [success, setSuccess] = useState<string | null>(null);
  const form = useForm<EventValues>({
    resolver: zodResolver(eventSchema),
    defaultValues: { title: "", category: "movie", language: "Telugu", duration_min: 150, description: "" },
  });
  const { errors } = form.formState;
  const create = useMutation({
    mutationFn: (values: EventValues) =>
      api<{ id: string }>("POST", "/catalog/admin/events", { body: values }),
    onSuccess: (event, values) => {
      onCreated({ id: event.id, title: values.title });
      setSuccess(`Event "${values.title}" created. Add a show for it in the "New show" tab.`);
      form.reset();
    },
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>New event</CardTitle>
        <CardDescription>
          A film, a stand-up set, a concert or a match. Shows schedule it at a venue.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          className="space-y-4"
          noValidate
          onSubmit={form.handleSubmit((v) => (setSuccess(null), create.mutate(v)))}
        >
          <div className="space-y-1.5">
            <Label htmlFor="e-title">Title</Label>
            <Input id="e-title" {...form.register("title")} aria-invalid={!!errors.title} />
            <FieldError message={errors.title?.message} />
          </div>
          <div className="grid gap-4 sm:grid-cols-3">
            <div className="space-y-1.5">
              <Label htmlFor="e-category">Category</Label>
              <Select id="e-category" {...form.register("category")}>
                {EVENT_CATEGORIES.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="e-language">Language</Label>
              <Input id="e-language" {...form.register("language")} aria-invalid={!!errors.language} />
              <FieldError message={errors.language?.message} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="e-duration">Duration (min)</Label>
              <Input
                id="e-duration"
                type="number"
                {...form.register("duration_min")}
                aria-invalid={!!errors.duration_min}
              />
              <FieldError message={errors.duration_min?.message} />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="e-description">Description</Label>
            <textarea
              id="e-description"
              rows={3}
              className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
              {...form.register("description")}
            />
          </div>
          <Result error={create.error} success={success} />
          <Button type="submit" disabled={create.isPending}>
            {create.isPending ? "Creating…" : "Create event"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

// --- show ----------------------------------------------------------------------------------

function ShowForm({ createdEvents }: { createdEvents: { id: string; title: string }[] }) {
  const [success, setSuccess] = useState<{ id: string } | null>(null);
  const [eventId, setEventId] = useState("");
  const [venueId, setVenueId] = useState("");
  const [startsAt, setStartsAt] = useState("");
  const [prices, setPrices] = useState<Record<string, string>>({});
  const venues = useQuery({
    queryKey: ["venues"],
    queryFn: () => api<VenueWithSeats[]>("GET", "/catalog/venues"),
  });
  const events = useQuery({
    queryKey: ["admin-events"],
    queryFn: () => api<Page<EventSummary>>("GET", "/catalog/events?size=50"),
  });
  const venue = venues.data?.find((v) => v.id === venueId);
  const eventOptions = [
    ...createdEvents,
    ...(events.data?.items ?? []).filter((e) => !createdEvents.some((c) => c.id === e.id)),
  ];

  const create = useMutation({
    mutationFn: () =>
      api<{ id: string }>("POST", "/catalog/admin/shows", {
        body: {
          event_id: eventId,
          venue_id: venueId,
          starts_at: istToIso(startsAt),
          price_by_category: Object.fromEntries(
            (venue?.categories ?? []).map((c) => [c, Math.round(Number(prices[c] ?? "0") * 100)]),
          ),
        },
      }),
    onSuccess: (show) => setSuccess(show),
  });
  const ready = eventId && venue && startsAt && venue.categories.every((c) => Number(prices[c]) > 0);

  return (
    <Card>
      <CardHeader>
        <CardTitle>New show</CardTitle>
        <CardDescription>
          An event at a venue at a time, with a price per seat category (in rupees).
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            setSuccess(null);
            create.mutate();
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="s-event">Event</Label>
            <Select id="s-event" value={eventId} onChange={(e) => setEventId(e.target.value)} required>
              <option value="">Choose an event…</option>
              {eventOptions.map((e) => (
                <option key={e.id} value={e.id}>
                  {e.title}
                </option>
              ))}
            </Select>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="s-venue">Venue</Label>
              <Select id="s-venue" value={venueId} onChange={(e) => setVenueId(e.target.value)} required>
                <option value="">Choose a venue…</option>
                {venues.data?.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.name}, {v.city} ({v.seat_count} seats)
                  </option>
                ))}
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="s-starts">Starts at (IST)</Label>
              <Input
                id="s-starts"
                type="datetime-local"
                value={startsAt}
                onChange={(e) => setStartsAt(e.target.value)}
                required
              />
            </div>
          </div>
          {venue && (
            <fieldset className="grid gap-3 sm:grid-cols-3">
              <legend className="mb-2 text-sm font-medium">Prices (₹ per seat)</legend>
              {venue.categories.map((c) => (
                <div key={c} className="space-y-1.5">
                  <Label htmlFor={`price-${c}`}>{c}</Label>
                  <Input
                    id={`price-${c}`}
                    type="number"
                    min={1}
                    step="0.01"
                    value={prices[c] ?? ""}
                    onChange={(e) => setPrices((p) => ({ ...p, [c]: e.target.value }))}
                    required
                  />
                </div>
              ))}
            </fieldset>
          )}
          <Result error={create.error} success={null} />
          {success && (
            <Alert kind="success" title="Show created.">
              <Link to={`/shows/${success.id}`} className="underline">
                Open its seat map
              </Link>
            </Alert>
          )}
          <Button type="submit" disabled={!ready || create.isPending}>
            {create.isPending ? "Creating…" : "Create show"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
