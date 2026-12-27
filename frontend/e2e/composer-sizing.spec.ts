import { expect, test } from "@playwright/test";
import { waitForHydration } from "./fixtures/landing-results";

test("landing composer grows steadily while typing across the wrap point", async ({ page }) => {
  await page.goto("/");
  const input = page.getByRole("textbox");
  await waitForHydration(input);
  await page.evaluate(() => document.fonts.ready);

  const height = () => input.evaluate((element) => element.parentElement!.offsetHeight);
  const initial = await height();
  let previous = initial;
  const prompt = "A 70-year-old man lives alone and needs help with his daily expenses. What financial assistance can he get in Singapore?";
  for (const character of prompt) {
    await input.pressSequentially(character);
    const current = await height();
    expect(current, `Composer shrank after typing "${await input.inputValue()}"`)
      .toBeGreaterThanOrEqual(previous);
    previous = current;
  }
  expect(previous).toBeGreaterThan(initial);

  await input.fill("Financial help");
  await expect.poll(height).toBeLessThan(previous);
});
