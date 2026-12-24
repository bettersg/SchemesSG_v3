import { expect, test, type Page } from "@playwright/test";
import { waitForHydration } from "./fixtures/landing-results";

async function scrollInstantly(page: Page, top: number) {
  await page.evaluate(async (top) => {
    window.scrollTo({ top, behavior: "instant" });
    await new Promise<void>((resolve) => {
      requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
    });
  }, top);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(top);
}

for (const route of ["/developers", "/privacy", "/terms"]) {
  test(`${route} has a touch-sized return to the top after one viewport`, async ({
    page,
  }) => {
    await page.route(
      (url) => !["127.0.0.1", "localhost"].includes(url.hostname),
      (route) => route.abort(),
    );
    await page.goto(route);
    const menu = page.getByRole("button", { name: "Open menu" });
    await waitForHydration(menu);
    const backToTop = page.getByRole("button", { name: "Scroll to top" });
    const height = await page.evaluate(() => window.innerHeight);

    await scrollInstantly(page, height);
    await expect(backToTop).toHaveCount(0);

    await scrollInstantly(page, height + 120);
    await expect(backToTop).toBeVisible();
    const target = await backToTop.boundingBox();
    expect(target?.width).toBeGreaterThanOrEqual(44);
    expect(target?.height).toBeGreaterThanOrEqual(44);

    if (route === "/developers") {
      const navbar = page.locator("header").filter({ has: menu });
      const navbarTop = () =>
        navbar.evaluate((node) => node.getBoundingClientRect().top);

      await page.evaluate((top) => {
        window.dispatchEvent(new WheelEvent("wheel", { deltaY: 60 }));
        window.scrollTo({ top, behavior: "instant" });
        // Stabilize the capture target before exercising the same document's
        // scroll. Native scroll events can be grouped into the next frame.
        document.dispatchEvent(new Event("scroll"));
        document.dispatchEvent(new Event("scroll"));
      }, height + 240);
      await expect.poll(navbarTop).toBeLessThan(0);

      const immediatelyAfterClick = await backToTop.evaluate(
        (button: HTMLButtonElement) => {
          window.dispatchEvent(new WheelEvent("wheel", { deltaY: 60 }));
          button.click();
          return window.scrollY;
        },
      );

      expect(immediatelyAfterClick).toBe(0);
      await expect.poll(navbarTop).toBe(0);
      await expect(backToTop).toHaveCount(0);
    }
  });
}
