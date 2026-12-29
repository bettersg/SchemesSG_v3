import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import path from "node:path";
import {
  SCHEME_DETAIL,
  SCHEME_DETAIL_ID,
  interceptSchemeDetailJourney,
} from "./fixtures/catalog-scheme";

test("mobile scheme details remain accessible and actionable", async ({
  context,
  page,
}) => {
  await interceptSchemeDetailJourney(context);
  await page.goto(`/schemes/${SCHEME_DETAIL_ID}`);

  await expect(
    page.getByRole("heading", { name: SCHEME_DETAIL.scheme }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Who can apply" }),
  ).toBeVisible();
  const visitWebsite = page.getByRole("link", { name: "Visit website" });
  await expect(visitWebsite).toBeVisible();
  await expect(visitWebsite).toBeInViewport({ ratio: 1 });

  const accessibilityScan = await new AxeBuilder({ page })
    .include("main")
    .analyze();
  expect(accessibilityScan.violations).toEqual([]);
  await expect(page.locator("main")).toHaveScreenshot(
    "mobile-scheme-detail.png",
    {
      animations: "disabled",
      caret: "hide",
      scale: "css",
      stylePath: path.join(__dirname, "fixtures/visual-baseline.css"),
    },
  );

  await page.getByRole("link", { name: "How to apply" }).click();
  await expect(page.getByRole("heading", { name: "How to apply" })).toBeInViewport();

  // Where a fact comes from: a tap opens the card and leaves the page alone.
  await page.getByRole("button", { name: "Source 1: Bright Start: how to apply (2026)" }).tap();
  await expect(page.getByRole("link", { name: /Bright Start: how to apply \(2026\)/ })).toBeInViewport({ ratio: 1 });
  expect((await new AxeBuilder({ page }).include("main").analyze()).violations).toEqual([]);
  await page.touchscreen.tap(200, 100);
  await expect(page.getByRole("link", { name: /Bright Start: how to apply \(2026\)/ })).toHaveCount(0);

  await page.getByRole("link", { name: "Similar" }).click();
  await expect(page).toHaveURL(/#similar$/);
  await expect(
    page.getByRole("heading", { name: "Similar schemes" }),
  ).toBeInViewport();

  // Bars and footer leave the screen to the text.
  const footer = page.locator("main footer");
  const { footerShare, barShare } = await page.evaluate(() => {
    const share = (selector: string) =>
      document.querySelector(selector)!.getBoundingClientRect().height /
      window.innerHeight;
    return { footerShare: share("main footer"), barShare: share("main .fixed") };
  });
  expect(footerShare).toBeLessThanOrEqual(0.5);
  // The navbar is 70px and only shows while scrolling up.
  const navbarShare = 70 / page.viewportSize()!.height;
  expect(barShare + navbarShare).toBeLessThanOrEqual(0.2);

  // The last link is not left under the pinned bar when it takes focus.
  const lastLink = footer.getByRole("link").last();
  await lastLink.focus();
  const covered = await lastLink.evaluate((link) => {
    const bar = document.querySelector("main .fixed")!.getBoundingClientRect();
    return link.getBoundingClientRect().bottom > bar.top;
  });
  expect(covered).toBe(false);

  await page.setViewportSize({ width: 320, height: 640 });
  const sideways = await page
    .locator("main > div")
    .first()
    .evaluate((el) => el.scrollWidth - el.clientWidth);
  expect(sideways).toBe(0);
});
