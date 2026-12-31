import { expect, test } from "@playwright/test";
import {
  E2E_AUTH_TOKEN,
  E2E_FIREBASE_CONFIG,
  FOLLOW_UP,
  LANDING_ANSWER,
  LANDING_QUERY,
  LANDING_SCHEMES,
  interceptLandingResultsJourney,
  waitForHydration,
} from "./fixtures/landing-results";

test("user can search from the landing page and receive streamed results", async ({
  page,
}) => {
  const network = await interceptLandingResultsJourney(page);

  await page.goto("/");

  await expect(
    page.getByRole("heading", {
      name: "Find the Right Assistance Schemes in Singapore",
    }),
  ).toBeVisible();

  const searchInput = page.getByPlaceholder(
    "I'm a single parent looking for financial assistance…",
  );
  await waitForHydration(searchInput);
  // An empty box, and nothing sent yet.
  await expect(searchInput).toHaveValue("");
  expect(network.chatRequests).toEqual([]);
  const searchTab = page.getByRole("navigation", { name: "Navigation" }).getByRole("link", { name: "Search schemes" });
  await expect(searchTab).toHaveAttribute("aria-current", "page");
  await expect(searchTab).toHaveCSS("background-color", "rgb(250, 204, 21)");
  await expect(page.getByRole("navigation", { name: "Navigation" }).getByRole("link", { name: "Catalogue" })).toHaveCSS(
    "background-color",
    "rgba(0, 0, 0, 0)",
  );
  await page.evaluate(() => document.fonts.ready);
  // Type only the part that wraps. WebKit in CI needs about 0.2s for each key on this page.
  await searchInput.fill("A 70-year-old man lives alone and needs");

  // Sample the rendered composer in the browser while typing, so the check
  // catches a collapse between keystrokes without a Playwright call per character.
  const composer = await searchInput.evaluateHandle((element) => {
    const surface = element.parentElement!;
    const heights = [surface.offsetHeight];
    const observer = new MutationObserver(() => heights.push(surface.offsetHeight));
    observer.observe(surface, {
      attributes: true,
      attributeFilter: ["class", "style"],
      subtree: true,
    });
    return { heights, observer };
  });
  await searchInput.pressSequentially(" help with his daily expenses.", { delay: 10 });
  const heights = await composer.evaluate(({ heights, observer }) => {
    observer.disconnect();
    return heights;
  });
  await composer.dispose();
  const expandedHeight = heights[heights.length - 1];
  expect(expandedHeight).toBeGreaterThan(heights[0]);
  expect(heights).toEqual([...heights].sort((left, right) => left - right));

  await searchInput.fill("Financial help");
  await expect.poll(() => searchInput.evaluate((element) => element.parentElement!.offsetHeight))
    .toBeLessThan(expandedHeight);

  await searchInput.fill(LANDING_QUERY);
  await page.getByRole("button", { name: "Search" }).click();

  await expect(
    page.getByText(LANDING_ANSWER, { exact: true }).filter({ visible: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "How I found these (1 step)" }),
  ).toBeVisible();
  await expect(page.getByRole("status")).toHaveText("2 schemes found");

  for (const scheme of LANDING_SCHEMES) {
    await expect(
      page.getByRole("link", {
        name: `${scheme.scheme}, ${scheme.agency} (opens in new tab)`,
      }),
    ).toBeVisible();
  }

  await expect(
    page.getByText(FOLLOW_UP.label, { exact: true }).filter({ visible: true }),
  ).toBeVisible();
  await expect(
    page
      .getByPlaceholder("Ask a follow-up question…")
      .filter({ visible: true }),
  ).toBeEnabled();

  expect(network.authRequests).toEqual([
    {
      apiKey: E2E_FIREBASE_CONFIG.apiKey,
      method: "POST",
      operation: "signUp",
    },
    {
      apiKey: E2E_FIREBASE_CONFIG.apiKey,
      method: "POST",
      operation: "lookup",
    },
  ]);
  expect(network.chatRequests).toEqual([
    {
      authorization: `Bearer ${E2E_AUTH_TOKEN}`,
      body: { message: LANDING_QUERY },
      method: "POST",
    },
  ]);
});
