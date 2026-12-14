import { test, expect } from "@playwright/test";

test("unauthenticated user is redirected to /login", async ({ page }) => {
  await page.goto("/rounds");
  await expect(page).toHaveURL(/\/login/);
});
