import { expect, test } from "./read-only-fixture";
import { STAGING_ORIGIN } from "./read-only-network";

test("deployed staging renders the landing and catalog routes without writes", async ({
  page,
}) => {
  const landingResponse = await page.goto("/");
  expect(landingResponse?.status()).toBe(200);
  await expect(
    page.getByRole("heading", {
      name: "Find the Right Assistance Schemes in Singapore",
    }),
  ).toBeVisible();

  await page.getByRole("link", { name: "Catalogue", exact: true }).first().click();
  await expect(page).toHaveURL(`${STAGING_ORIGIN}/catalog`);
  await expect(
    page.getByRole("heading", { level: 1, name: /All schemes/ }),
  ).toBeVisible();
  await expect(
    page
      .locator("footer")
      .getByRole("link", { name: "Financial Assistance", exact: true }),
  ).toBeVisible();
});
