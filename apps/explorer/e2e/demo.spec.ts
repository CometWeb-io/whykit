import { expect, test } from "@playwright/test";
import { PAYMENTS_PORT } from "./ports.ts";

test("the live demo walks from the ledger change to its decision and replacement source", async ({ page }) => {
  await page.goto(`http://127.0.0.1:${PAYMENTS_PORT}/`);
  await page.getByRole("link", { name: "Try the live demo" }).click();
  await expect(page.locator("main h1")).toHaveText("What needs review before changing the payments ledger?");
  const note = page.locator("main .markdown");
  await expect(note).toContainText("src/payments/ledger.py");
  await expect(note).toContainText("Needs review.");
  await expect(note).toContainText("Applies.");
  await expect(note).toContainText("Before merging, check that each ledger entry carries its currency.");
  await note.getByRole("link", { name: "D-001, Store money as integer cents" }).click();
  await expect(page.locator("main h1")).toHaveText("Store money as integer cents");
  const evidence = page.locator(".card").filter({ hasText: "Finance audit checklist, 2025" });
  await expect(evidence).toContainText(/E-001.*retired/);
  await evidence.getByRole("link", { name: "E-005" }).click();
  const source = page.getByRole("row").filter({ hasText: "E-005" });
  await expect(source).toContainText("active");
  await expect(source).toContainText("Auditors now also require currency codes on every stored amount");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    await page.evaluate(() => document.documentElement.clientWidth),
  );
});
