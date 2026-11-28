import { type KeyboardEvent, useMemo } from "react";
import { rupees } from "@/lib/format";
import type { Seat } from "@/lib/types";
import { categoryColours, type SeatState, seatState } from "@/lib/seats";
import { cn } from "@/lib/utils";

export interface SeatMapProps {
  seats: Seat[];
  prices: Record<string, number>;
  booked?: ReadonlySet<string>;
  held?: ReadonlySet<string>;
  /** Seats in the viewer's own hold (shown as theirs, not as someone else's). */
  mine?: ReadonlySet<string>;
  selected?: ReadonlySet<string>;
  onToggle?: (seatId: string) => void;
  maxSelected?: number;
}

const SEAT = 26;
const GAP = 6;
const ROW_LABEL = 28;
const SECTION_GAP = 34;

interface Row {
  label: string;
  seats: Seat[];
}
interface Section {
  name: string;
  category: string;
  rows: Row[];
}

function layout(seats: Seat[]): Section[] {
  const sections = new Map<string, Section>();
  for (const seat of seats) {
    let section = sections.get(seat.section);
    if (!section) {
      section = { name: seat.section, category: seat.category, rows: [] };
      sections.set(seat.section, section);
    }
    let row = section.rows.find((r) => r.label === seat.row);
    if (!row) {
      row = { label: seat.row, seats: [] };
      section.rows.push(row);
    }
    row.seats.push(seat);
  }
  for (const section of sections.values()) {
    section.rows.sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
    for (const row of section.rows) row.seats.sort((a, b) => a.number - b.number);
  }
  return [...sections.values()];
}

export function SeatMap({
  seats,
  prices,
  booked,
  held,
  mine,
  selected,
  onToggle,
  maxSelected = 10,
}: SeatMapProps) {
  const sections = useMemo(() => layout(seats), [seats]);
  const colours = useMemo(() => categoryColours(Object.keys(prices)), [prices]);
  const widest = Math.max(1, ...sections.flatMap((s) => s.rows.map((r) => r.seats.length)));
  const width = ROW_LABEL * 2 + widest * (SEAT + GAP);
  const full = (selected?.size ?? 0) >= maxSelected;

  // Stack the sections vertically below the screen / stage marker.
  const placed = sections.map((section, i) => ({
    section,
    top: 40 + sections.slice(0, i).reduce((h, s) => h + 22 + s.rows.length * (SEAT + GAP) + SECTION_GAP, 0),
  }));
  const last = placed.at(-1);
  const height = last ? last.top + 22 + last.section.rows.length * (SEAT + GAP) + 8 : 60;

  function activate(seat: Seat, state: SeatState) {
    if (!onToggle) return;
    if (state === "available" && full) return;
    if (state === "available" || state === "selected") onToggle(seat.id);
  }

  function onKey(event: KeyboardEvent<SVGGElement>, seat: Seat, state: SeatState) {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      activate(seat, state);
    }
  }

  return (
    <div className="overflow-x-auto">
      <svg
        role="group"
        aria-label="Seat map"
        viewBox={`0 0 ${width} ${height}`}
        className="mx-auto w-full min-w-[320px] select-none"
        style={{ maxWidth: Math.max(width, 360) }}
      >
        <path
          d={`M ${width * 0.15} 22 Q ${width / 2} 6 ${width * 0.85} 22`}
          className="fill-none stroke-muted-foreground/60"
          strokeWidth={3}
          strokeLinecap="round"
        />
        <text
          x={width / 2}
          y={34}
          textAnchor="middle"
          className="fill-muted-foreground text-[10px] tracking-[0.3em]"
        >
          SCREEN / STAGE
        </text>
        {placed.map(({ section, top }) => {
          const colour = colours[section.category] ?? "#64748b";
          return (
            <g key={section.name}>
              <text
                x={width / 2}
                y={top + 12}
                textAnchor="middle"
                className="fill-muted-foreground text-[11px]"
              >
                {section.name} · {section.category}
                {prices[section.category] !== undefined ? ` · ${rupees(prices[section.category] ?? 0)}` : ""}
              </text>
              {section.rows.map((row, r) => {
                const rowY = top + 22 + r * (SEAT + GAP);
                const rowX = ROW_LABEL + ((widest - row.seats.length) * (SEAT + GAP)) / 2;
                return (
                  <g key={row.label}>
                    <text x={10} y={rowY + SEAT / 2 + 4} className="fill-muted-foreground text-[11px]">
                      {row.label}
                    </text>
                    {row.seats.map((seat, i) => {
                      const state = seatState(seat.id, { booked, held, mine, selected });
                      const interactive =
                        !!onToggle && (state === "selected" || (state === "available" && !full));
                      const label = `${section.name} ${row.label}${seat.number}, ${seat.category}, ${rupees(
                        prices[seat.category] ?? 0,
                      )}, ${state === "mine" ? "held by you" : state}`;
                      return (
                        <g
                          key={seat.id}
                          role="checkbox"
                          aria-checked={state === "selected" || state === "mine"}
                          aria-disabled={!interactive}
                          aria-label={label}
                          data-seat-id={seat.id}
                          data-state={state}
                          tabIndex={interactive ? 0 : -1}
                          onClick={() => activate(seat, state)}
                          onKeyDown={(e) => onKey(e, seat, state)}
                          className={cn(
                            "outline-none",
                            interactive ? "cursor-pointer" : "cursor-not-allowed",
                          )}
                        >
                          <title>{label}</title>
                          <rect
                            x={rowX + i * (SEAT + GAP)}
                            y={rowY}
                            width={SEAT}
                            height={SEAT}
                            rx={6}
                            strokeWidth={2}
                            className={cn(
                              "transition-colors",
                              state === "booked" && "fill-seat-booked stroke-seat-booked",
                              state === "held" && "fill-seat-held stroke-seat-held",
                              (state === "selected" || state === "mine") && "fill-primary stroke-primary",
                            )}
                            style={
                              state === "available" ? { fill: `${colour}33`, stroke: colour } : undefined
                            }
                          />
                          <text
                            x={rowX + i * (SEAT + GAP) + SEAT / 2}
                            y={rowY + SEAT / 2 + 4}
                            textAnchor="middle"
                            className={cn(
                              "pointer-events-none text-[10px]",
                              state === "selected" || state === "mine"
                                ? "fill-primary-foreground"
                                : "fill-foreground/70",
                            )}
                          >
                            {state === "booked" ? "×" : seat.number}
                          </text>
                        </g>
                      );
                    })}
                  </g>
                );
              })}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function SeatLegend({ prices }: { prices: Record<string, number> }) {
  const colours = categoryColours(Object.keys(prices));
  const states: [string, string][] = [
    ["Selected", "bg-primary"],
    ["Held by someone", "bg-seat-held"],
    ["Sold", "bg-seat-booked"],
  ];
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-muted-foreground">
      {Object.entries(prices)
        .sort(([, a], [, b]) => b - a)
        .map(([category, price]) => (
          <span key={category} className="inline-flex items-center gap-1.5">
            <span
              className="size-3.5 rounded-[4px] border-2"
              style={{ background: `${colours[category]}33`, borderColor: colours[category] }}
            />
            {category} {rupees(price)}
          </span>
        ))}
      {states.map(([label, cls]) => (
        <span key={label} className="inline-flex items-center gap-1.5">
          <span className={cn("size-3.5 rounded-[4px]", cls)} />
          {label}
        </span>
      ))}
    </div>
  );
}
