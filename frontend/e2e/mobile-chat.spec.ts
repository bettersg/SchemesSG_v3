import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import path from "node:path";
import {
  LANDING_ANSWER,
  LANDING_QUERY,
  LANDING_SCHEMES,
  interceptLandingResultsJourney,
  waitForHydration,
} from "./fixtures/landing-results";
import { interceptChatStreamScenarios } from "./fixtures/chat-resilience";
import { expectLongReplyGlides } from "./fixtures/reply-motion";

test("mobile navigation and chat result tabs remain usable", async ({ page }) => {
  await interceptLandingResultsJourney(page);
  await page.goto("/");
  await waitForHydration(page.getByRole("textbox"));

  const header = page.getByRole("banner");
  await header.getByRole("button", { name: "Open menu" }).click();
  for (const linkName of ["Catalogue", "Contribute", "About"]) {
    await expect(header.getByRole("link", { name: linkName })).toBeVisible();
  }
  await header.getByRole("button", { name: "Close menu" }).click();

  await page.getByRole("textbox").fill(LANDING_QUERY);
  await page.getByRole("button", { name: "Search", exact: true }).click();

  const chatTab = page.getByRole("tab", { name: "Chat" });
  const schemesTab = page.getByRole("tab", { name: "Schemes" });
  const schemeUpdateNotice = page.getByRole("button", {
    name: "2 schemes found",
  });
  await expect(chatTab).toHaveAttribute("aria-selected", "true");
  await expect(
    page.getByText(LANDING_ANSWER, { exact: true }).filter({ visible: true }),
  ).toBeVisible();

  await schemeUpdateNotice.click();
  await expect(schemesTab).toHaveAttribute("aria-selected", "true");
  for (const scheme of LANDING_SCHEMES) {
    await expect(
      page.getByRole("link", {
        name: `${scheme.scheme}, ${scheme.agency} (opens in new tab)`,
      }),
    ).toBeVisible();
  }

  await chatTab.click();
  await expect(chatTab).toHaveAttribute("aria-selected", "true");
  await expect(
    page.getByText(LANDING_ANSWER, { exact: true }).filter({ visible: true }),
  ).toBeVisible();
  await expect(schemeUpdateNotice.locator("..")).toHaveCSS("opacity", "1");
  await expect(schemesTab).toHaveAccessibleName(/^Schemes$/);
  const accessibilityScan = await new AxeBuilder({ page })
    .include("main")
    .analyze();
  expect(accessibilityScan.violations).toEqual([]);
  await expect(
    page
      .getByText("Anonymous · Not a government service · AI can be wrong", { exact: true })
      .filter({ visible: true }),
  ).toBeInViewport({ ratio: 1 });
  await expect(page.locator("main")).toHaveScreenshot("mobile-chat.png", {
    animations: "disabled",
    caret: "hide",
    scale: "css",
    stylePath: path.join(__dirname, "fixtures/visual-baseline.css"),
  });
});

test("a comparison table scrolls sideways inside the reply (#527)", async ({ page }) => {
  const table = [
    "Here is how the options differ:",
    "",
    "| Programme | Best suited for | Main support |",
    "|---|---|---|",
    "| **Work Start (Community Support Office)** | Jobseekers returning after a long break | Workshops, job coaching and job matching |",
    "| **Skills Bridge (Family Assistance Board)** | Caregivers who need flexible hours | Course fees and a training allowance |",
    "",
    "Tell me which one fits and I can explain how to apply.",
  ].join("\n");
  const streamedChunks = table.match(/[^]{1,12}/g) ?? [];
  await interceptChatStreamScenarios(page, [
    {
      events: [
        ...streamedChunks.map((chunk) => ({
          type: "text",
          data: { blockIndex: 0, chunk },
          delayMs: 20,
        })),
        { type: "done", data: {} },
      ],
      finish: "complete",
    },
  ]);
  await page.goto("/");
  await waitForHydration(page.getByRole("textbox"));
  await page.getByRole("textbox").fill("Compare programmes for people returning to work");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Copy response" }).filter({ visible: true }),
  ).toBeVisible();

  const scroller = page.getByRole("region", { name: "Table" });
  await expect(scroller.getByRole("columnheader")).toHaveText([
    "Programme",
    "Best suited for",
    "Main support",
  ]);
  await expect(scroller.getByRole("columnheader").last()).not.toBeInViewport({ ratio: 1 });
  await scroller.focus();
  await expect(async () => {
    await page.keyboard.press("ArrowRight");
    await expect(scroller.getByRole("columnheader").last()).toBeInViewport({ ratio: 1, timeout: 200 });
  }).toPass({ timeout: 5000 });
  expect(
    await scroller.evaluate((el) => {
      const overflowingAncestors: string[] = [];
      for (let node = el.parentElement; node; node = node.parentElement) {
        if (node.scrollWidth > node.clientWidth) overflowingAncestors.push(node.className);
      }
      return overflowingAncestors;
    }),
  ).toEqual([]);
  const accessibilityScan = await new AxeBuilder({ page }).include("main").analyze();
  expect(accessibilityScan.violations).toEqual([]);
});

// Narrow screens overflow sooner, so the glide case is the common one here.
// The stays-put check runs on desktop; see fixtures/reply-motion.ts.
test.describe("with motion enabled", () => {
  test.use({ contextOptions: { reducedMotion: "no-preference" } });

  test("a long reply glides up to make room for the follow-ups instead of snapping (#515)", ({
    page,
  }) => expectLongReplyGlides(page));
});
