import { render, screen, within } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "@/providers";
import { CompactFooter, Footer } from "./footer";

afterEach(() => {
  vi.useRealTimers();
});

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

  it("keeps the served page when the browser is already in the next year", () => {
    const page = (
      <AppProviders>
        <Component />
      </AppProviders>
    );
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-31T12:00:00Z") });
    const container = document.body.appendChild(document.createElement("div"));
    container.innerHTML = renderToString(page);
    const servedLink = within(container).getByRole("link", { name: "FAQ" });

    vi.setSystemTime(new Date("2027-01-01T12:00:00Z"));
    const onRecoverableError = vi.fn();
    render(page, { container, hydrate: true, onRecoverableError });

    expect(onRecoverableError).not.toHaveBeenCalled();
    expect(within(container).getByRole("link", { name: "FAQ" })).toBe(servedLink);
    expect(screen.getByText(/© \d{4} Schemes\.sg/)).toBeVisible();
  });
});
