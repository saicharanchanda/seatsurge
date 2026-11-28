import { idempotencyKeyFor, istToIso, loginSchema, safeNext, signupSchema } from "@/lib/helpers";

describe("auth pages", () => {
  it("only redirects to same-site paths after login", () => {
    expect(safeNext("/bookings/1")).toBe("/bookings/1");
    expect(safeNext("//evil.example")).toBe("/");
    expect(safeNext("https://evil.example")).toBe("/");
    expect(safeNext(String.raw`/\evil.example`)).toBe("/");
    expect(safeNext(null)).toBe("/");
  });

  it("validates signup like the API does", () => {
    expect(signupSchema.safeParse({ email: "a@b.co", password: "short", confirm: "short" }).success).toBe(
      false,
    );
    expect(
      signupSchema.safeParse({ email: "a@b.co", password: "long enough pw", confirm: "different" }).success,
    ).toBe(false);
    expect(
      signupSchema.safeParse({ email: "a@b.co", password: "long enough pw", confirm: "long enough pw" })
        .success,
    ).toBe(true);
    expect(loginSchema.safeParse({ email: "nope", password: "x" }).success).toBe(false);
  });
});

describe("booking pages", () => {
  it("reuses one Idempotency-Key per hold", () => {
    const first = idempotencyKeyFor("hold-1");
    expect(idempotencyKeyFor("hold-1")).toBe(first);
    expect(idempotencyKeyFor("hold-2")).not.toBe(first);
  });

  it("reads admin show times as IST", () => {
    expect(istToIso("2026-12-05T19:30")).toBe("2026-12-05T14:00:00.000Z");
  });
});
