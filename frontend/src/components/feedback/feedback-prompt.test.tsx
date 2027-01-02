import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import FeedbackPrompt from "./feedback-prompt";
import { I18nWrapper } from "@/test/i18n-wrapper";

const originalClipboard = Object.getOwnPropertyDescriptor(
  navigator,
  "clipboard",
);

afterEach(() => {
  if (originalClipboard) {
    Object.defineProperty(navigator, "clipboard", originalClipboard);
  } else {
    Reflect.deleteProperty(navigator, "clipboard");
  }
});

/** The row with a parent that keeps the rating once it saves, as the chat page does. */
function renderRating({
  rating: initialRating,
  ask = true,
}: { rating?: "up" | "down"; ask?: boolean } = {}) {
  let settle: (saved: boolean) => void = () => {};
  const onMsgRate = vi.fn<(rating: "up" | "down" | null) => void>();

  function Row() {
    const [rating, setRating] = useState(initialRating);
    return (
      <FeedbackPrompt
        variant="rating"
        text="A useful answer"
        rating={rating}
        ask={ask}
        onMsgRate={async (next) => {
          onMsgRate(next);
          const saved = await new Promise<boolean>((resolve) => (settle = resolve));
          if (saved) setRating(next ?? undefined);
          return saved;
        }}
      />
    );
  }

  render(
    <I18nWrapper>
      <Row />
    </I18nWrapper>,
  );
  return { onMsgRate, finishSaving: (saved: boolean) => act(async () => settle(saved)) };
}

const pressed = () =>
  screen
    .queryAllByRole("button", { pressed: true })
    .map((button) => button.getAttribute("aria-label"));

describe("FeedbackPrompt", () => {
  it("copies a completed chat response", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    renderRating();

    fireEvent.click(screen.getByRole("button", { name: "Copy response" }));
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith("A useful answer"),
    );
    expect(screen.getByRole("button", { name: "Copied" })).toBeVisible();
  });

  describe("rating an answer (#561)", () => {
    it("asks in words, and names the buttons' group with the question", () => {
      renderRating();

      expect(screen.getByText("Was this answer helpful?")).toBeVisible();
      expect(
        screen.getByRole("group", { name: "Was this answer helpful?" }),
      ).toContainElement(screen.getByRole("button", { name: "Helpful" }));
    });

    it("shows the rating at once, and says thank you only when it has saved", async () => {
      const { onMsgRate, finishSaving } = renderRating();

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      expect(onMsgRate).toHaveBeenLastCalledWith("up");
      expect(pressed()).toEqual(["Helpful"]);
      expect(screen.queryByText("Thank you.")).toBeNull();

      await finishSaving(true);
      expect(screen.getByText("Thank you.")).toHaveAttribute("aria-live", "polite");
      expect(pressed()).toEqual(["Helpful"]);
    });

    it("ignores more taps while one is saving", async () => {
      const { onMsgRate, finishSaving } = renderRating();

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      const other = screen.getByRole("button", { name: "Not helpful" });
      expect(other).toHaveAttribute("aria-disabled", "true");
      fireEvent.click(other);
      expect(onMsgRate).toHaveBeenCalledTimes(1);

      await finishSaving(true);
      fireEvent.click(other);
      expect(onMsgRate).toHaveBeenLastCalledWith("down");
    });

    it("removes the rating with the same thumb, and asks again", async () => {
      const { onMsgRate, finishSaving } = renderRating({ rating: "down" });
      expect(screen.getByText("Thank you.")).toBeVisible();

      fireEvent.click(screen.getByRole("button", { name: "Not helpful" }));
      expect(onMsgRate).toHaveBeenLastCalledWith(null);

      await finishSaving(true);
      expect(pressed()).toEqual([]);
      expect(screen.queryByText("Thank you.")).toBeNull();
      expect(screen.getByText("Was this answer helpful?")).toBeVisible();
    });

    it.each([
      { was: undefined, back: [] },
      { was: "down" as const, back: ["Not helpful"] },
    ])("puts the thumb back and says so when saving fails (was $was)", async ({ was, back }) => {
      const { finishSaving } = renderRating({ rating: was });

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      await finishSaving(false);
      expect(pressed()).toEqual(back);
      expect(screen.getByText("Not saved. Try again.")).toHaveAttribute("aria-live", "polite");

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      expect(screen.queryByText("Not saved. Try again.")).toBeNull();
      await finishSaving(true);
      expect(pressed()).toEqual(["Helpful"]);
      expect(screen.getByText("Thank you.")).toBeVisible();
    });

    it("keeps plain icons without the question, but still says when saving fails", async () => {
      const scrollIntoView = vi.spyOn(Element.prototype, "scrollIntoView");
      const { finishSaving } = renderRating({ ask: false });
      expect(screen.getByRole("group", { name: "Response actions" })).toBeVisible();
      expect(screen.queryByText("Was this answer helpful?")).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      await finishSaving(false);
      expect(screen.getByText("Not saved. Try again.")).toBeVisible();
      // The words can land below the visible part of the chat.
      expect(scrollIntoView.mock.contexts).toEqual([screen.getByRole("group")]);

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      await finishSaving(true);
      expect(pressed()).toEqual(["Helpful"]);
      expect(screen.queryByText("Thank you.")).toBeNull();
    });
  });

  it("links users to the contribution form", () => {
    render(
      <I18nWrapper>
        <FeedbackPrompt variant="contribution" />
      </I18nWrapper>,
    );

    expect(
      screen.getByRole("link", { name: "Contribute a new scheme" }),
    ).toHaveAttribute("href", "/contribute");
  });
});
