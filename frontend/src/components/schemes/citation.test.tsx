import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it } from "vitest";
import { I18nWrapper } from "@/test/i18n-wrapper";
import Citation from "./citation";

const page = () =>
  render(
    <I18nWrapper>
      <p>
        consent <Citation number="2" href="https://www.lakeside.org.sg/safe-place" title="Lakeside Family Services: Safe Place" />{" "}
        <Citation number="3" href="https://safeplace.org.sg/form.pdf" />
      </p>
      <button type="button">Elsewhere</button>
    </I18nWrapper>,
  );
const two = () => screen.getByRole("button", { name: "Source 2: Lakeside Family Services: Safe Place" });
const three = () => screen.getByRole("button", { name: "Source 3: safeplace.org.sg" });

beforeAll(() => {
  // jsdom hides a popover, as browsers do, but has no way to show one.
  HTMLElement.prototype.showPopover = function () {
    this.removeAttribute("popover");
  };
});

describe("Citation", () => {
  it("opens one link that names the page and its site, and leaves the page itself alone", async () => {
    page();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(two()).toHaveAttribute("aria-expanded", "false");

    await userEvent.click(two());

    expect(two()).toHaveAttribute("aria-expanded", "true");
    const link = screen.getByRole("link");
    expect(link).toHaveAccessibleName("Lakeside Family Services: Safe Place lakeside.org.sg (opens in a new tab)");
    expect(link).toHaveAttribute("href", "https://www.lakeside.org.sg/safe-place");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("uses the site name once when the page has no title", async () => {
    page();
    await userEvent.click(three());
    expect(screen.getByRole("link")).toHaveAccessibleName("safeplace.org.sg (opens in a new tab)");
  });

  it("closes on the number again, on anything else, and when another opens", async () => {
    page();
    await userEvent.click(two());
    await userEvent.click(two());
    expect(screen.queryByRole("link")).not.toBeInTheDocument();

    await userEvent.click(two());
    await userEvent.click(three());
    expect(two()).toHaveAttribute("aria-expanded", "false");
    expect(screen.getAllByRole("link")).toHaveLength(1);

    fireEvent.pointerDown(document.body, { pointerType: "touch" });
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("works from the keyboard: Enter opens, Tab reaches the link, Esc closes and returns", async () => {
    page();
    await userEvent.tab();
    await userEvent.keyboard("{Enter}");
    await userEvent.tab();
    expect(screen.getByRole("link")).toHaveFocus();

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(two()).toHaveFocus();
  });

  it("does not stay open behind someone who tabs on", async () => {
    page();
    await userEvent.tab();
    await userEvent.keyboard("{Enter}");
    await userEvent.tab();
    await userEvent.tab();
    expect(three()).toHaveFocus();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("opens for a mouse resting on it, waits while it moves to the link, and stays after a click", async () => {
    page();
    await userEvent.hover(two());
    await userEvent.hover(screen.getByRole("link"));
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(screen.getByRole("link")).toBeInTheDocument();

    await userEvent.unhover(screen.getByRole("link"));
    await waitFor(() => expect(screen.queryByRole("link")).not.toBeInTheDocument());

    await userEvent.hover(two());
    await userEvent.click(two());
    await userEvent.unhover(two());
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(screen.getByRole("link")).toBeInTheDocument();
  });

  it("ignores a finger until it taps", () => {
    page();
    fireEvent.pointerEnter(two(), { pointerType: "touch" });
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });
});
