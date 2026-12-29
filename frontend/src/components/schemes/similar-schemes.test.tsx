import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "@/providers";
import SimilarSchemes from "./similar-schemes";

const schemes = Array.from({ length: 12 }, (_, i) => ({
  schemeId: `scheme-${i}`,
  schemeName: `Scheme ${i}`,
  agency: `Agency ${i}`,
  image: "",
  summary: "",
  look: { hue: null, onDark: false },
}));

/** jsdom has no layout, so give the row a width and a scroll position. */
function layOut({ content, visible }: { content: number; visible: number }) {
  vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(content);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(visible);
}

const show = () =>
  render(
    <AppProviders>
      <SimilarSchemes schemes={schemes} />
    </AppProviders>,
  );

afterEach(() => vi.restoreAllMocks());

describe("SimilarSchemes arrows", () => {
  it("move the row, and at each end say so without losing keyboard focus", () => {
    layOut({ content: 2000, visible: 1000 });
    show();
    const row = screen.getByRole("list");
    const scrollBy = vi.fn();
    row.scrollBy = scrollBy;
    const next = screen.getByRole("button", { name: "Show more schemes" });
    const previous = screen.getByRole("button", { name: "Show previous schemes" });
    expect(previous).toHaveAttribute("aria-disabled", "true");

    next.focus();
    fireEvent.click(next);
    expect(scrollBy).toHaveBeenCalledWith(expect.objectContaining({ left: 800 }));

    act(() => {
      row.scrollLeft = 1000;
      fireEvent.scroll(row);
    });
    expect(next).toHaveAttribute("aria-disabled", "true");
    expect(next).toHaveFocus();
    expect(previous).toHaveAttribute("aria-disabled", "false");
  });

  it("are absent when every scheme already fits", () => {
    layOut({ content: 900, visible: 900 });
    show();

    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
