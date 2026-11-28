import { expect, test } from "@playwright/test";

// Happy path: sign up (logs you in), pick an event, a show and a free seat, hold, pay, see CONFIRMED.
// `make e2e` runs the worker with PAYMENT_DECLINE_RATE=0 so the simulated payment always succeeds.
test("a new user books a seat and gets a confirmed ticket", async ({ page }) => {
  const email = `e2e-${Date.now()}@example.com`;
  const password = `pw-${crypto.randomUUID()}`;

  await page.goto("/signup");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByText(email)).toBeVisible(); // logged in: email in the header

  await expect(page.getByText(/upcoming events/)).toBeVisible();
  await page.locator("main ul li a").first().click();
  await expect(page.getByRole("heading", { name: "Shows" })).toBeVisible();
  await page.locator('a[href^="/shows/"]').first().click();

  const seat = page.locator('[data-state="available"]').first();
  await expect(seat).toBeVisible();
  await seat.click();
  await expect(page.locator('[data-state="selected"]')).toHaveCount(1);
  await page.getByRole("button", { name: /Hold 1 seat/ }).click();

  await expect(page).toHaveURL(/\/checkout\//);
  await expect(page.getByTestId("hold-countdown")).toHaveText(/\d:\d\d/); // hold countdown
  await page.getByRole("button", { name: /^Pay / }).click();

  await expect(page).toHaveURL(/\/bookings\/[0-9a-f-]{36}$/);
  await expect(page.locator('[data-status="CONFIRMED"]')).toBeVisible({ timeout: 30_000 });
  const code = (await page.getByTestId("ticket-code").textContent())?.trim() ?? "";
  expect(code).toMatch(/^[A-Z2-9]{10}$/);

  await page.getByRole("link", { name: "My bookings", exact: true }).click();
  await expect(page.getByText(code)).toBeVisible();
});
