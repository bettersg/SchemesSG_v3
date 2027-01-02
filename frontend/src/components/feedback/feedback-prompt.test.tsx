import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import FeedbackPrompt from "./feedback-prompt";
import { useMessageRatings, type Rating } from "@/hooks/use-message-ratings";
import { fetchWithAuth } from "@/lib/api";
import type { Message } from "@/types/chat";
import { I18nWrapper } from "@/test/i18n-wrapper";

const originalClipboard = Object.getOwnPropertyDescriptor(
  navigator,
  "clipboard",
);

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  if (originalClipboard) {
    Object.defineProperty(navigator, "clipboard", originalClipboard);
  } else {
    Reflect.deleteProperty(navigator, "clipboard");
  }
});

vi.mock("@/lib/api", () => ({ fetchWithAuth: vi.fn() }));

/** The row with the chat's real way of saving. Each save waits for finishSaving. */
function renderRating({
  rating,
  ask = true,
}: { rating?: Rating; ask?: boolean } = {}) {
  let settle: (saved: boolean) => void = () => {};
  const onSave = vi.fn<(rating: Rating | null) => void>();
  vi.mocked(fetchWithAuth).mockImplementation(async (_url, options) => {
    onSave(JSON.parse(String(options?.body)).rating);
    return new Promise((resolve) => {
      settle = (saved) => resolve(new Response(null, { status: saved ? 200 : 500 }));
    });
  });

  function Row() {
    const [messages, setMessages] = useState<Message[]>([
      { type: "bot", text: "A useful answer", rating },
    ]);
    const { tapThumb, ratingSave } = useMessageRatings(messages, setMessages, "session-1");
    const [message] = messages;
    return (
      <FeedbackPrompt
        variant="rating"
        text={message.text}
        rating={message.type === "bot" ? message.rating : undefined}
        ask={ask}
        save={ratingSave(0)}
        onThumb={(thumb) => tapThumb(0, thumb)}
      />
    );
  }

  render(
    <I18nWrapper>
      <Row />
    </I18nWrapper>,
  );
  return {
    onSave,
    finishSaving: (saved: boolean) => act(async () => settle(saved)),
    /** The reply is in, but the page hasn't redrawn yet. */
    replyWithoutRedraw: async () => {
      settle(true);
      for (let i = 0; i < 20; i++) await Promise.resolve();
    },
  };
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
      const { onSave, finishSaving } = renderRating();

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      expect(onSave).toHaveBeenLastCalledWith("up");
      expect(pressed()).toEqual(["Helpful"]);
      expect(screen.queryByText("Thank you.")).toBeNull();

      await finishSaving(true);
      expect(screen.getByText("Thank you.")).toHaveAttribute("aria-live", "polite");
      expect(pressed()).toEqual(["Helpful"]);
    });

    it("sends a double tap once", async () => {
      const { onSave, finishSaving } = renderRating();

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      await finishSaving(true);
      expect(onSave.mock.calls).toEqual([["up"]]);
      expect(pressed()).toEqual(["Helpful"]);

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      await finishSaving(true);
      expect(onSave.mock.calls).toEqual([["up"], [null]]);
      expect(pressed()).toEqual([]);
    });

    it("saves a correction made while the first tap is saving, after it", async () => {
      const { onSave, finishSaving } = renderRating();

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      fireEvent.click(screen.getByRole("button", { name: "Not helpful" }));
      expect(pressed()).toEqual(["Not helpful"]);
      expect(onSave.mock.calls).toEqual([["up"]]);

      await finishSaving(true);
      expect(onSave.mock.calls).toEqual([["up"], ["down"]]);
      expect(pressed()).toEqual(["Not helpful"]);
      expect(screen.queryByText("Thank you.")).toBeNull();

      await finishSaving(true);
      expect(pressed()).toEqual(["Not helpful"]);
      expect(screen.getByText("Thank you.")).toBeVisible();
    });

    it("saves a tap that lands just as the save before it ends", async () => {
      const { onSave, finishSaving, replyWithoutRedraw } = renderRating();

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      await replyWithoutRedraw();
      fireEvent.click(screen.getByRole("button", { name: "Not helpful" }));
      await finishSaving(true);
      expect(onSave.mock.calls).toEqual([["up"], ["down"]]);
      expect(pressed()).toEqual(["Not helpful"]);
      expect(screen.getByText("Thank you.")).toBeVisible();
    });

    it("goes back to the rating that did save when the correction doesn't", async () => {
      const { finishSaving } = renderRating();

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      fireEvent.click(screen.getByRole("button", { name: "Not helpful" }));
      await finishSaving(true);
      await finishSaving(false);
      expect(pressed()).toEqual(["Helpful"]);
      expect(screen.getByText("Rating not saved. Try again.")).toBeVisible();
    });

    it("removes the rating with the same thumb, and asks again", async () => {
      const { onSave, finishSaving } = renderRating({ rating: "down" });
      expect(screen.getByText("Thank you.")).toBeVisible();

      fireEvent.click(screen.getByRole("button", { name: "Not helpful" }));
      expect(onSave).toHaveBeenLastCalledWith(null);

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
      expect(screen.getByText("Rating not saved. Try again.")).toHaveAttribute("aria-live", "polite");

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      expect(screen.queryByText("Rating not saved. Try again.")).toBeNull();
      await finishSaving(true);
      expect(pressed()).toEqual(["Helpful"]);
      expect(screen.getByText("Thank you.")).toBeVisible();
    });

    it("keeps plain icons without the question, but still says when saving fails", async () => {
      const { finishSaving } = renderRating({ ask: false });
      expect(screen.getByRole("group", { name: "Response actions" })).toBeVisible();
      expect(screen.queryByText("Was this answer helpful?")).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      await finishSaving(false);
      expect(screen.getByText("Rating not saved. Try again.")).toBeVisible();

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      await finishSaving(true);
      expect(pressed()).toEqual(["Helpful"]);
      expect(screen.queryByText("Thank you.")).toBeNull();
    });

    it.each([
      { where: "its words land below the visible chat", seenTop: 500, scrolls: 1 },
      { where: "they have scrolled past it", seenTop: 540, scrolls: 0 },
    ])("scrolls to a failed rating when $where: $scrolls", async ({ seenTop, scrolls }) => {
      vi.stubGlobal(
        "IntersectionObserver",
        class {
          constructor(private report: (entries: unknown[]) => void) {}
          observe() {
            this.report([
              { isIntersecting: true, intersectionRect: { top: seenTop }, boundingClientRect: { top: 500 } },
            ]);
          }
          disconnect() {}
        },
      );
      const scrollIntoView = vi.spyOn(Element.prototype, "scrollIntoView");
      const { finishSaving } = renderRating();

      fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
      await finishSaving(false);
      expect(scrollIntoView).toHaveBeenCalledTimes(scrolls);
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
