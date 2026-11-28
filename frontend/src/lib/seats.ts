import type { SeatMapProps } from "@/components/SeatMap";

export type SeatState = "available" | "selected" | "held" | "booked" | "mine";

const KNOWN: Record<string, string> = {
  PLATINUM: "#8b5cf6",
  RECLINER: "#8b5cf6",
  VIP: "#8b5cf6",
  GOLD: "#f59e0b",
  PREMIUM: "#f59e0b",
  SILVER: "#0ea5e9",
  EXECUTIVE: "#0ea5e9",
  BRONZE: "#10b981",
  CLASSIC: "#10b981",
};
const PALETTE = ["#ec4899", "#14b8a6", "#6366f1", "#84cc16", "#f97316"];

/** One colour per category: known names get their usual colour, the rest a stable palette slot. */
export function categoryColours(categories: string[]): Record<string, string> {
  const out: Record<string, string> = {};
  let next = 0;
  for (const category of [...categories].sort()) {
    out[category] = KNOWN[category] ?? PALETTE[next++ % PALETTE.length] ?? "#64748b";
  }
  return out;
}

export function seatState(
  id: string,
  { booked, held, mine, selected }: Pick<SeatMapProps, "booked" | "held" | "mine" | "selected">,
): SeatState {
  if (mine?.has(id)) return "mine";
  if (booked?.has(id)) return "booked";
  if (held?.has(id)) return "held";
  if (selected?.has(id)) return "selected";
  return "available";
}
