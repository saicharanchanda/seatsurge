import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SeatMap } from "@/components/SeatMap";
import { categoryColours, seatState } from "@/lib/seats";
import type { Seat } from "@/lib/types";

const seats: Seat[] = [
  { id: "a1", section: "Front", row: "A", number: 1, category: "GOLD" },
  { id: "a2", section: "Front", row: "A", number: 2, category: "GOLD" },
  { id: "b1", section: "Back", row: "B", number: 1, category: "SILVER" },
  { id: "b2", section: "Back", row: "B", number: 2, category: "SILVER" },
];
const prices = { GOLD: 50000, SILVER: 30000 };

describe("SeatMap", () => {
  it("renders every seat with its state for screen readers", () => {
    render(
      <SeatMap
        seats={seats}
        prices={prices}
        booked={new Set(["a1"])}
        held={new Set(["b1"])}
        selected={new Set(["a2"])}
      />,
    );
    expect(screen.getAllByRole("checkbox")).toHaveLength(4);
    expect(screen.getByRole("checkbox", { name: /Front A1, GOLD, ₹500, booked/ })).toHaveAttribute(
      "data-state",
      "booked",
    );
    expect(screen.getByRole("checkbox", { name: /Back B1.*held/ })).toHaveAttribute("data-state", "held");
    expect(screen.getByRole("checkbox", { name: /Front A2/ })).toHaveAttribute("aria-checked", "true");
  });

  it("toggles available and selected seats, never booked or held ones", async () => {
    const onToggle = vi.fn();
    render(
      <SeatMap
        seats={seats}
        prices={prices}
        booked={new Set(["a1"])}
        held={new Set(["b1"])}
        selected={new Set(["a2"])}
        onToggle={onToggle}
      />,
    );
    const user = userEvent.setup();

    await user.click(screen.getByRole("checkbox", { name: /Front A1/ }));
    await user.click(screen.getByRole("checkbox", { name: /Back B1/ }));
    await user.click(screen.getByRole("checkbox", { name: /Back B2/ }));
    await user.click(screen.getByRole("checkbox", { name: /Front A2/ }));

    expect(onToggle.mock.calls).toEqual([["b2"], ["a2"]]);
  });

  it("is keyboard operable and stops adding at the limit", async () => {
    const onToggle = vi.fn();
    render(
      <SeatMap
        seats={seats}
        prices={prices}
        selected={new Set(["a1"])}
        onToggle={onToggle}
        maxSelected={1}
      />,
    );
    const user = userEvent.setup();

    screen.getByRole("checkbox", { name: /Front A1/ }).focus();
    await user.keyboard("{Enter}");
    await user.click(screen.getByRole("checkbox", { name: /Back B2/ })); // limit reached: ignored

    expect(onToggle.mock.calls).toEqual([["a1"]]);
  });

  it("works out seat states and stable colours", () => {
    expect(seatState("x", { mine: new Set(["x"]), booked: new Set(["x"]) })).toBe("mine");
    expect(seatState("x", {})).toBe("available");
    expect(categoryColours(["SILVER", "GOLD", "WEIRD"])).toEqual({
      GOLD: "#f59e0b",
      SILVER: "#0ea5e9",
      WEIRD: "#ec4899",
    });
  });
});
