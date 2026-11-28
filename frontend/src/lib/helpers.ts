// Pure helpers used by the pages (kept out of component files so React fast refresh works).
import { z } from "zod";

/** Only same-site paths: "/x" yes, "//evil.example" or "https://…" no (no open redirect). */
export function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/\\") ? next : "/";
}

export const loginSchema = z.object({
  email: z.email("Enter a valid email address"),
  password: z.string().min(1, "Enter your password"),
});
export const signupSchema = z
  .object({
    email: z.email("Enter a valid email address").max(254),
    password: z.string().min(12, "Use at least 12 characters").max(128),
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, { path: ["confirm"], message: "Passwords don't match" })
  .refine((v) => v.password.trim().toLowerCase() !== v.email.trim().toLowerCase(), {
    path: ["password"],
    message: "Password must not be your email address",
  });

/** One Idempotency-Key per hold, kept across reloads, so retrying "Pay" can never book twice. */
export function idempotencyKeyFor(holdId: string): string {
  const storageKey = `idem:${holdId}`;
  let key = sessionStorage.getItem(storageKey);
  if (!key) {
    key =
      typeof crypto.randomUUID === "function"
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    sessionStorage.setItem(storageKey, key);
  }
  return key;
}

/** "2026-12-05T19:30" typed in IST → an aware ISO timestamp. */
export function istToIso(local: string): string {
  return new Date(`${local}:00+05:30`).toISOString();
}
