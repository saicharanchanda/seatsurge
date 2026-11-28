import { countdown, minutes, rupees } from "@/lib/format";

describe("format", () => {
  it("formats paise as rupees without floats leaking", () => {
    expect(rupees(50000)).toBe("₹500");
    expect(rupees(12345)).toBe("₹123.45");
    expect(rupees(150000000)).toBe("₹15,00,000"); // Indian digit grouping
  });

  it("formats countdowns and never goes negative", () => {
    expect(countdown(299.9)).toBe("4:59");
    expect(countdown(5)).toBe("0:05");
    expect(countdown(-3)).toBe("0:00");
  });

  it("formats durations", () => {
    expect(minutes(150)).toBe("2h 30m");
    expect(minutes(120)).toBe("2h");
    expect(minutes(45)).toBe("45m");
  });
});
