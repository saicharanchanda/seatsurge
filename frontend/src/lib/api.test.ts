import { ApiError, api, errorMessage, setCsrfToken, toApiError } from "@/lib/api";

function mockFetch(status: number, body: unknown) {
  const fn = vi.fn().mockImplementation(() =>
    Promise.resolve(
      new Response(body === null ? null : JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json", "X-Request-ID": "req-1" },
      }),
    ),
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(null);
});

describe("api", () => {
  it("sends the CSRF token on writes only, and same-origin credentials", async () => {
    const fetch = mockFetch(200, { ok: true });
    setCsrfToken("tok");

    await api("GET", "/booking/bookings");
    await api("POST", "/booking/holds", { body: { a: 1 } });

    const [, getInit] = fetch.mock.calls[0] as [string, RequestInit];
    const [url, postInit] = fetch.mock.calls[1] as [string, RequestInit];
    expect((getInit.headers as Record<string, string>)["X-CSRF-Token"]).toBeUndefined();
    expect((postInit.headers as Record<string, string>)["X-CSRF-Token"]).toBe("tok");
    expect(url).toBe("/api/booking/holds");
    expect(postInit.credentials).toBe("same-origin");
    expect(postInit.body).toBe('{"a":1}');
  });

  it("turns the standard error body into an ApiError", async () => {
    mockFetch(409, {
      error: {
        code: "seats_unavailable",
        message: "Some seats are no longer available",
        details: [{ field: "seat_ids", message: "s1" }],
        request_id: "r9",
      },
    });

    const err = await api("POST", "/booking/holds").catch((e: unknown) => e);

    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, code: "seats_unavailable", requestId: "r9" });
    expect((err as ApiError).details[0]?.message).toBe("s1");
  });

  it("handles 204 and non-JSON errors", async () => {
    mockFetch(204, null);
    await expect(api("DELETE", "/booking/holds/x")).resolves.toBeUndefined();
    const err = toApiError(new Response("", { status: 429 }), null);
    expect(err.code).toBe("rate_limited");
  });

  it("explains validation errors field by field", () => {
    const err = new ApiError(422, "validation_error", "Request validation failed", [
      { field: "body.email", message: "value is not a valid email address" },
    ]);
    expect(errorMessage(err)).toBe("email: value is not a valid email address");
    expect(errorMessage(new Error("boom"))).toBe("Something went wrong");
  });
});
