import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AppProviders } from "@/providers";
import { CompactFooter, Footer } from "./footer";

describe.each([
  ["full", Footer],
  ["compact", CompactFooter],
])("%s footer", (_, Component) => {
  it("reaches the About page's sections from any page", () => {
    render(
      <AppProviders>
        <Component />
      </AppProviders>,
    );
    const footer = within(screen.getByRole("contentinfo"));

    expect(footer.getByRole("link", { name: "Features" })).toHaveAttribute("href", "/about#features");
    expect(footer.getByRole("link", { name: "FAQ" })).toHaveAttribute("href", "/about#faq");
    expect(footer.getAllByRole("link", { name: "Legal & Safety", hidden: true })[0]).toHaveAttribute("href", "/catalog/legal-safety");
  });
});
