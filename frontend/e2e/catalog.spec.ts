import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import path from "node:path";
import {
  CATALOG_SCHEMES,
  interceptCatalogSchemeJourney,
} from "./fixtures/catalog-scheme";

const publicCatalogRead = {
  resource: "catalog",
  authorization: null,
  initiator: "server",
  cursor: null,
  limit: "60",
  method: "GET",
} as const;

test("user sees schemes on arrival and narrows them by category", async ({
  page,
}) => {
  test.setTimeout(60_000);
  const network = await interceptCatalogSchemeJourney(page);
  const firstScheme = page.getByRole("link", {
    name: `${CATALOG_SCHEMES[0].scheme}, ${CATALOG_SCHEMES[0].agency} (opens in new tab)`,
  });

  await page.goto("/catalog");

  // Schemes are on screen straight away, with no category to choose first.
  await expect(
    page.getByRole("heading", { level: 1, name: /All schemes/ }),
  ).toBeVisible();
  await expect(firstScheme).toBeVisible();
  await expect(page.getByText("(4)", { exact: true })).toBeVisible();

  await page
    .getByRole("button", { name: "All Schemes: browse by category" })
    .click();
  await page
    .getByRole("dialog")
    .getByRole("link", { name: "Financial Assistance" })
    .click();
  // `next dev` compiles `/catalog/[category]` on the first navigation to it, and
  // the router holds the URL until that payload arrives.
  await expect(page).toHaveURL("/catalog/financial-assistance", {
    timeout: 20_000,
  });
  await expect(
    page.getByRole("heading", { level: 1, name: /Financial Assistance/ }),
  ).toBeVisible();
  await expect(firstScheme).toBeVisible();
  await expect(page.getByText("(3)", { exact: true })).toBeVisible();

  const accessibilityScan = await new AxeBuilder({ page })
    .include("main")
    .analyze();
  expect(accessibilityScan.violations).toEqual([]);
  await page.mouse.move(1200, 750);
  await expect(page.locator("main")).toHaveScreenshot("catalog-grid.png", {
    animations: "disabled",
    caret: "hide",
    scale: "css",
    stylePath: path.join(__dirname, "fixtures/visual-baseline.css"),
  });

  // Each route reads its own first page on the server, anonymously and exactly
  // once. A "browser" entry here would be a page refetching after hydration.
  const catalogRequests = (await network.readPublicFixtureRequests()).filter(
    (request) => request.resource === "catalog",
  );
  expect(catalogRequests).toEqual([
    { ...publicCatalogRead, category: null },
    { ...publicCatalogRead, category: "Financial Assistance" },
  ]);

  await page.goto("/catalog/education");
  await expect(
    page.getByText("No schemes found", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("(0)", { exact: true })).toBeVisible();
});

test("an old /catalog/all link lands on the unfiltered catalog", async ({
  page,
  request,
}) => {
  // Permanent, so search engines move the old URL's standing onto /catalog.
  const redirect = await request.get("/catalog/all", { maxRedirects: 0 });
  expect(redirect.status()).toBe(308);
  expect(redirect.headers()["location"]).toBe("/catalog");

  await interceptCatalogSchemeJourney(page);
  await page.goto("/catalog/all");
  await expect(page).toHaveURL("/catalog");
  await expect(
    page.getByRole("heading", { level: 1, name: /All schemes/ }),
  ).toBeVisible();
  const catalogueTab = page.getByRole("navigation", { name: "Navigation" }).getByRole("link", { name: "Catalogue" });
  await expect(catalogueTab).toHaveAttribute("aria-current", "page");
  await expect(catalogueTab).toHaveCSS("background-color", "rgb(250, 204, 21)");
  await expect(page.getByRole("navigation", { name: "Navigation" }).getByRole("link", { name: "Search schemes" })).toHaveCSS(
    "background-color",
    "rgba(0, 0, 0, 0)",
  );
});

test("category links are in the footer without opening the picker", async ({
  page,
  request,
}) => {
  await interceptCatalogSchemeJourney(page);

  await page.goto("/catalog");
  await expect(
    page.getByRole("heading", { level: 1, name: /All schemes/ }),
  ).toBeVisible();

  const footer = page.locator("footer");
  await expect(
    footer.locator('a[href="/catalog/financial-assistance"]').first(),
  ).toBeAttached();

  // After the page load, so `next dev` has compiled the route: a raw request
  // that arrives mid-compile can have its connection reset. Raw HTML carries no
  // JavaScript, so these links are what a crawler sees.
  const rawHtml = await request.get("/catalog");
  expect(rawHtml.ok()).toBe(true);
  const body = await rawHtml.text();
  expect(body).toContain('href="/catalog/financial-assistance"');
  const catalogLinks = body.match(/href="\/catalog\/[a-z-]+"/g) || [];
  const uniqueCategoryLinks = new Set(
    catalogLinks.filter((link) => link !== 'href="/catalog/all"'),
  );
  expect(uniqueCategoryLinks.size).toBeGreaterThan(1);
});

test("two areas tapped before the first navigation commits are both kept", async ({
  page,
}) => {
  test.setTimeout(60_000);
  await interceptCatalogSchemeJourney(page);
  await page.goto("/catalog");
  await expect(
    page.getByRole("heading", { level: 1, name: /All schemes/ }),
  ).toBeVisible();

  // Hold every client navigation, as a slow connection would, so the second
  // tap lands while the first is still in flight.
  await page.route(/[?&]_rsc=/, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 1_500));
    await route.fallback();
  });

  await page
    .getByRole("button", { name: /All areas: filter by planning area/ })
    .click();
  const panel = page.getByRole("dialog");
  await panel.getByRole("link", { name: "Bedok" }).click();
  await panel.getByRole("link", { name: "Bishan" }).click();

  await expect(page).toHaveURL("/catalog?area=BEDOK&area=BISHAN", {
    timeout: 20_000,
  });
});
