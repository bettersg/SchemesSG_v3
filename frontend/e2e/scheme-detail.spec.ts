import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import {
  CATALOG_SCHEMES,
  EXTERNAL_SCHEME_URL,
  SCHEME_DETAIL,
  SCHEME_DETAIL_ID,
  interceptCatalogSchemeJourney,
  interceptSchemeDetailJourney,
} from "./fixtures/catalog-scheme";
import { LANDING_ANSWER, LANDING_QUERY } from "./fixtures/landing-results";

test("user can open a catalog scheme and continue to its official website", async ({
  context,
  page,
}) => {
  // Three first visits (catalog, scheme page, agency site), each of which
  // `next dev` may still be compiling under a full parallel run.
  test.setTimeout(60_000);
  const network = await interceptCatalogSchemeJourney(page);
  await interceptSchemeDetailJourney(context);
  await page.goto("/catalog");

  const schemeLink = page.getByRole("link", {
    name: `${CATALOG_SCHEMES[0].scheme}, ${CATALOG_SCHEMES[0].agency} (opens in new tab)`,
  });
  await expect(schemeLink).toHaveAttribute(
    "href",
    `/schemes/${SCHEME_DETAIL_ID}`,
  );
  await expect(schemeLink).toHaveAttribute("target", "_blank");

  const schemePopupPromise = page.waitForEvent("popup");
  await schemeLink.click();
  const schemePage = await schemePopupPromise;

  await expect(schemePage).toHaveURL(`/schemes/${SCHEME_DETAIL_ID}`);
  await expect(
    schemePage.getByRole("heading", { name: SCHEME_DETAIL.scheme }),
  ).toBeVisible();
  await expect(schemePage.getByText(SCHEME_DETAIL.summary!)).toBeVisible();
  await expect(
    schemePage.getByRole("heading", { name: "Who can apply" }),
  ).toBeVisible();
  await expect(
    schemePage.getByRole("heading", { name: "How to apply" }),
  ).toBeVisible();

  const externalPopupPromise = schemePage.waitForEvent("popup");
  await schemePage.getByRole("link", { name: "Visit website" }).click();
  const externalPage = await externalPopupPromise;
  await expect(externalPage).toHaveURL(EXTERNAL_SCHEME_URL);
  await expect(
    externalPage.getByRole("heading", { name: "Bright Start application" }),
  ).toBeVisible();

  // The detail route is a public build-time read: it must reach the API from the
  // server and anonymously, exactly like the static export does.
  const schemeRequests = (await network.readPublicFixtureRequests()).filter(
    (request) => request.resource === "scheme",
  );
  expect(schemeRequests).toEqual(
    expect.arrayContaining([
      {
        resource: "scheme",
        authorization: null,
        initiator: "server",
        method: "GET",
        schemeId: SCHEME_DETAIL_ID,
      },
    ]),
  );

  // The number on an audience tag is the size of the list it opens.
  await schemePage
    .getByRole("link", { name: /^Families with children ?, 2 schemes$/ })
    .click();
  await expect(schemePage).toHaveURL("/catalog?audience=Families+with+children", { timeout: 20_000 });
  await expect(schemePage.getByRole("heading", { level: 1, name: /^Families with children ?\(2\)$/ })).toBeVisible();
  await schemePage.getByRole("link", { name: "Remove filter: Families with children" }).click();
  await expect(schemePage.getByRole("heading", { level: 1, name: /^All schemes ?\(4\)$/ })).toBeVisible();
});

test("an inactive scheme's page warns that its website failed our check", async ({
  page,
}) => {
  await page.goto("/schemes/dead-link-support");

  await expect(
    page.getByRole("heading", { name: "Dead Link Support", level: 1 }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", {
      name: "We couldn't reach this scheme's website",
    }),
  ).toBeVisible();
  await expect(
    page.getByText(/details below may be out of date/i),
  ).toBeVisible();

  const accessibilityScan = await new AxeBuilder({ page })
    .include("main")
    .analyze();
  expect(accessibilityScan.violations).toEqual([]);
});

test("a scheme page always leaves a way on: breadcrumb, one button, similar schemes, search", async ({
  context,
  page,
  request,
}) => {
  test.setTimeout(60_000);
  const network = await interceptCatalogSchemeJourney(page);
  await interceptSchemeDetailJourney(context);

  await page.goto(`/schemes/${SCHEME_DETAIL_ID}`);
  await expect(
    page.getByRole("heading", { name: SCHEME_DETAIL.scheme }),
  ).toBeVisible();

  // After the page load, so `next dev` has compiled the route. Scoped to the
  // breadcrumb because the footer links every category on this page too.
  const rawHtml = await request.get(`/schemes/${SCHEME_DETAIL_ID}`);
  expect(rawHtml.ok()).toBe(true);
  const html = await rawHtml.text();
  const serverBreadcrumb = html.match(
    /<nav[^>]*aria-label="Breadcrumb"[^>]*>[\s\S]*?<\/nav>/,
  )?.[0];
  expect(serverBreadcrumb).toContain('href="/catalog"');
  expect(serverBreadcrumb).toContain('href="/catalog/financial-assistance"');
  // Links that search engines and people without JavaScript rely on.
  expect(html).toContain('href="/schemes/family-care-fund"');
  expect(html).toContain('href="/catalog/legal-safety"');

  const breadcrumb = page.getByLabel("Breadcrumb");
  const catalogLink = breadcrumb.getByRole("link", { name: "Catalogue" });
  await expect(catalogLink).toBeVisible();
  await expect(catalogLink).toHaveAttribute("href", "/catalog");

  const schemeType = SCHEME_DETAIL.scheme_type;
  expect(schemeType).toBeDefined();
  expect(schemeType?.length).toBeGreaterThan(0);
  const firstCategory = schemeType?.[0];
  expect(firstCategory).toBeDefined();

  const expectedCategory = firstCategory?.toLowerCase().replace(/\s+/g, "-");
  const categoryLink = breadcrumb.getByRole("link", {
    name: firstCategory,
  });
  await expect(categoryLink).toBeVisible();
  await expect(categoryLink).toHaveAttribute(
    "href",
    `/catalog/${expectedCategory}`,
  );

  const similar = page.getByRole("region", { name: "Similar schemes" });
  await expect(similar.getByRole("link", { name: /Family Care Fund/ })).toHaveAttribute(
    "href",
    "/schemes/family-care-fund",
  );

  // Wherever they have scrolled to, exactly one "Visit website" is on screen,
  // and what is pinned stays under a fifth of it.
  const scroller = page.locator("main > div").first();
  const { height, viewport } = await scroller.evaluate((el) => ({
    height: el.scrollHeight,
    viewport: window.innerHeight,
  }));
  // Small steps first: a jump skips the moment one button hands over to the other.
  for (let top = 0; top <= height; top += top < viewport ? 30 : viewport / 2) {
    await scroller.evaluate((el, y) => el.scrollTo({ top: y, behavior: "instant" }), top);
    await expect
      .poll(() =>
        page.getByRole("link", { name: "Visit website" }).evaluateAll(
          (links) =>
            links.filter((link) => {
              const box = link.getBoundingClientRect();
              return box.height > 0 && box.bottom > 70 && box.top < window.innerHeight;
            }).length,
        ),
      )
      .toBe(1);
  }
  // The pinned strip comes first in the page; the header's own button is off screen.
  const strip = page.getByRole("link", { name: "Visit website" }).first();
  const stripBottom = await strip.evaluate(
    (link) => link.parentElement!.parentElement!.getBoundingClientRect().bottom,
  );
  expect(stripBottom / viewport).toBeLessThanOrEqual(0.2);

  const accessibilityScan = await new AxeBuilder({ page })
    .include("main")
    .analyze();
  expect(accessibilityScan.violations).toEqual([]);

  // A similar scheme opens in place, at the top.
  await similar.getByRole("link", { name: /Family Care Fund/ }).click();
  await expect(page).toHaveURL("/schemes/family-care-fund", { timeout: 20_000 });
  await expect(page.getByRole("heading", { level: 1, name: "Family Care Fund" })).toBeInViewport();

  // What they type in the search box is searched for, and only when they say so.
  expect(network.chatRequests).toEqual([]);
  await page.getByRole("textbox", { name: "Describe your situation" }).fill(LANDING_QUERY);
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page).toHaveURL("/", { timeout: 20_000 });
  await expect(page.getByText(LANDING_QUERY, { exact: true }).filter({ visible: true })).toBeVisible();
  await expect(page.getByText(LANDING_ANSWER, { exact: true }).filter({ visible: true })).toBeVisible();
  expect(network.chatRequests).toHaveLength(1);
  // The scheme goes with it, and the chat says so.
  expect(network.chatRequests[0].body).toMatchObject({ message: LANDING_QUERY, schemeID: "family-care-fund" });
  await expect(page.getByRole("link", { name: "Family Care Fund" }).filter({ visible: true })).toHaveAttribute("href", "/schemes/family-care-fund");
});

test("the footer's FAQ link opens About at the FAQ", async ({ context, page }) => {
  await interceptSchemeDetailJourney(context);
  await page.goto(`/schemes/${SCHEME_DETAIL_ID}`);
  await page.locator("footer").getByRole("link", { name: "FAQ" }).click();
  await expect(page).toHaveURL("/about#faq", { timeout: 20_000 });
  await expect(page.locator("#faq")).toBeInViewport({ timeout: 20_000 });
});
