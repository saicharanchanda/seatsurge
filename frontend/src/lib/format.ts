// Money is integer paise end to end; only formatting turns it into rupees.
const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 });

export function rupees(paise: number): string {
  return inr.format(paise / 100).replace(/\.00$/, "");
}

// Shows are in Hyderabad: always display IST, whatever the browser's time zone.
const TZ = "Asia/Kolkata";

export function showTime(iso: string): string {
  return new Intl.DateTimeFormat("en-IN", {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
    timeZone: TZ,
  }).format(new Date(iso));
}

export function showDay(iso: string): string {
  return new Intl.DateTimeFormat("en-IN", {
    weekday: "long",
    day: "numeric",
    month: "long",
    timeZone: TZ,
  }).format(new Date(iso));
}

export function clock(iso: string): string {
  return new Intl.DateTimeFormat("en-IN", { hour: "numeric", minute: "2-digit", timeZone: TZ }).format(
    new Date(iso),
  );
}

/** "4:05" for a number of seconds; never negative. */
export function countdown(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function minutes(duration: number): string {
  const h = Math.floor(duration / 60);
  const m = duration % 60;
  return h ? `${h}h${m ? ` ${m}m` : ""}` : `${m}m`;
}
