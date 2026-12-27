import { expect, test } from "@playwright/test";

test("the desktop navigation highlights the current page", async ({ page }) => {
  await page.goto("/");
  const search = page.getByRole("tab", { name: "Search schemes" });
  const catalogue = page.getByRole("tab", { name: "Catalogue" });

  await expect(search).toHaveAttribute("aria-selected", "true");
  await expect(search).toHaveCSS("background-color", "rgb(250, 204, 21)");
  await expect(catalogue).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");

  await page.getByRole("link", { name: "Catalogue", exact: true }).first().click();
  await expect(page).toHaveURL(/\/catalog$/);
  await expect(catalogue).toHaveAttribute("aria-selected", "true");
  await expect(catalogue).toHaveCSS("background-color", "rgb(250, 204, 21)");
  await expect(search).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
});
