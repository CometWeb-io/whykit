import { readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { gunzipSync } from "node:zlib";
import { expect, test } from "@playwright/test";

const BUILD = resolve(import.meta.dirname, ".build");

test("public builds omit private notes, rows and dependent titles from every asset", () => {
  for (const site of ["public", "public-single", "public-md", "public-md-single", "public-name", "public-name-single"]) {
    const root = join(BUILD, site);
    const files = readdirSync(root, { recursive: true, withFileTypes: true }).filter(file => file.isFile());
    let artifact = files.map(file => readFileSync(join(file.parentPath, file.name), "utf8")).join("\n");
    if (site.endsWith("-single")) {
      const blocks = [...artifact.matchAll(/<script type="application\/json" id="whykit-chunk-[^"]+">([^<]+)<\/script>/g)];
      expect(blocks).toHaveLength(3);
      artifact += blocks.map(match => gunzipSync(Buffer.from(match[1]!, "base64")).toString("utf8")).join("\n");
    }
    expect(artifact.includes("VISIBLE-PUBLIC-CANARY"), site + " retains public text").toBe(true);
    expect(artifact.includes("PUBLIC-ROW-CANARY"), site + " retains public evidence").toBe(true);
    for (const marker of ["PRIVATE-ROW-CANARY", "PRIVATE-TITLE-CANARY", "PRIVATE-BODY-CANARY",
      "DEPENDENT-TITLE-CANARY", "ROW-DEPENDENT-CANARY", "notes/private-source", "notes/private-reference", "E-001"]) {
      expect(artifact.includes(marker), site + " omits " + marker).toBe(false);
    }
  }
});

for (const site of ["public-single", "public-md-single", "public-name-single"]) {
  test(`${site} renders its retained note and public evidence`, async ({ page }) => {
    const url = pathToFileURL(join(BUILD, site, "index.html")).href;
    await page.goto(url + "#doc=notes%2Fpublic-safe");
    await expect(page.locator("main h1")).toContainText("Public export fixture");
    await expect(page.locator("main")).toContainText("VISIBLE-PUBLIC-CANARY");
    await page.goto(url + "#view=evidence");
    await expect(page.locator("main h1")).toHaveText("Evidence");
    await expect(page.locator("main")).toContainText("PUBLIC-ROW-CANARY");
  });
}

test("the public graph exposes both CLI wikilinks as navigable backlinks", async ({ page }) => {
  const url = pathToFileURL(join(BUILD, "public-single", "index.html")).href;
  for (const [label, target] of [["Route map", "road"], ["HTTP runbook", "http-runbook"]] as const) {
    await page.goto(url + "#doc=notes%2Fpublic-safe");
    const relations = page.locator("section.relations");
    await relations.getByRole("link", { name: label }).click();
    await expect(page).toHaveURL(url + "#doc=notes%2F" + target);
    await expect(relations).toContainText("Referenced by");
    await relations.getByRole("link", { name: "Public export fixture" }).click();
    await expect(page.locator("main h1")).toHaveText("Public export fixture");
  }
});

test("a link opens the exact indexed document even when its ID ends in .MD", async ({ page }) => {
  const url = pathToFileURL(join(BUILD, "public-single", "index.html")).href;
  await page.goto(url + "#doc=notes%2Fpublic-safe");
  await page.getByRole("link", { name: "the fee guide" }).click();
  await expect(page).toHaveURL(url + "#doc=notes%2Fguide.MD");
  await expect(page.locator("main h1")).toHaveText("Fee guide");
  await page.reload();
  await expect(page).toHaveTitle("Fee guide · WhyKit Explorer");
});

test("the decisions list opens records exported from alternate wikilink spellings", async ({ page }) => {
  const url = pathToFileURL(join(BUILD, "public-single", "index.html")).href;
  for (const [title, id] of [
    ["Route by extension", "d-001-route-by-extension"],
    ["Route by uppercase path", "d-002-route-by-uppercase-path"],
    ["Route by basename", "d-003-route-by-basename"],
  ] as const) {
    await page.goto(url + "#view=decisions");
    await page.getByRole("button", { name: new RegExp(title) }).click();
    await expect(page).toHaveURL(url + "#doc=06-decisions%2F" + id);
    await expect(page.locator("main h1")).toHaveText(title);
  }
});
