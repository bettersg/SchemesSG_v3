import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ChatPage from "@/components/chat/chat-page";
import { CHAT_STORAGE_KEYS } from "@/lib/chat-storage";
import { ChatProvider, useChat } from "@/providers";
import { catalogScheme } from "@/test/fixtures/catalog";
import {
  stubChatEnvironment,
  streamResponse,
} from "@/test/fixtures/chat-stream";
import { TEST_API_URL } from "@/test/mocks/handlers";
import { server } from "@/test/mocks/server";
import { I18nWrapper } from "@/test/i18n-wrapper";

const analyticsMocks = vi.hoisted(() => ({ track: vi.fn() }));

vi.mock("@/lib/analytics", () => analyticsMocks);

vi.mock("@/lib/auth-gateway", () => ({
  getAuthToken: async () => "test-auth-token",
}));

function ChatJourney({
  message = "I need support",
  previousAnswer,
}: {
  message?: string;
  previousAnswer?: string;
}) {
  const chat = useChat();
  const [started, setStarted] = useState(false);

  // Mirrors ChatHome: it owns the "chat started" latch and ChatPage clears it
  // through onReset.
  if (started) return <ChatPage onReset={() => setStarted(false)} />;

  return (
    <button
      type="button"
      onClick={() => {
        chat.setMessages([
          ...(previousAnswer
            ? [{ type: "bot" as const, text: previousAnswer }]
            : []),
          { type: "user", text: message },
        ]);
        setStarted(true);
      }}
    >
      Start chat
    </button>
  );
}

beforeEach(() => {
  stubChatEnvironment();
  analyticsMocks.track.mockClear();
});

/** An answer's rating as the chat keeps it, which is only once it has saved. */
const keptRating = (index: number) =>
  JSON.parse(sessionStorage.getItem(CHAT_STORAGE_KEYS.messages) ?? "[]")[index]?.rating;

describe("chat provider flow", () => {
  it("commits a streamed answer, schemes, follow-ups, and rating", async () => {
    const feedbackRequests: unknown[] = [];
    server.use(
      http.post(`${TEST_API_URL}/agent_chat_message`, () =>
        streamResponse([
          {
            type: "action_message",
            data: {
              phase: "search",
              label: "Searching",
              message: "Checking schemes",
            },
          },
          {
            type: "status",
            data: { phase: "session_started", sessionID: "session-123" },
          },
          { type: "text", data: { text: "Here is support for your family." } },
          { type: "schemes_update", data: { schemes: [catalogScheme] } },
          {
            type: "followups",
            data: { items: { Housing: "Show housing support" } },
          },
        ]),
      ),
      http.post(`${TEST_API_URL}/feedback`, async ({ request }) => {
        feedbackRequests.push(await request.json());
        return HttpResponse.json({ success: true });
      }),
    );
    const user = userEvent.setup();
    render(
      <I18nWrapper>
        <ChatProvider>
        <ChatJourney />
      </ChatProvider>
      </I18nWrapper>,
    );

    await user.click(screen.getByRole("button", { name: "Start chat" }));

    expect(
      (await screen.findAllByText("Here is support for your family.")).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getAllByRole("link", {
        name: /Test Support Scheme, Community Support Agency/,
      }).length,
    ).toBeGreaterThan(0);
    await waitFor(() =>
      expect(analyticsMocks.track).toHaveBeenCalledWith(
        "chat_answer_shown",
        expect.objectContaining({
          schemes_found: 1,
          ms_to_first_results: expect.any(Number),
        }),
      ),
    );

    await user.click(
      screen.getAllByLabelText("Housing: Show housing support")[0],
    );
    expect(screen.getAllByRole("textbox", { name: "" })[0]).toHaveValue(
      "Show housing support",
    );

    await user.click(
      screen.getAllByRole("button", { name: "Helpful" })[0],
    );
    await waitFor(() => expect(feedbackRequests).toHaveLength(1));
    expect(feedbackRequests[0]).toEqual({
      source: "chat",
      sessionId: "session-123",
      messageIndex: 1,
      rating: "up",
    });

    for (const [rating, pressed] of [["down", "true"], [null, "false"]] as const) {
      const notHelpful = screen.getAllByRole("button", { name: "Not helpful" })[0];
      await user.click(notHelpful);
      await waitFor(() => expect(keptRating(1)).toBe(rating ?? undefined));
      expect(feedbackRequests.at(-1)).toMatchObject({ messageIndex: 1, rating });
      expect(notHelpful).toHaveAttribute("aria-pressed", pressed);
    }
  });

  it("rolls a failed turn back into the composer for retry", async () => {
    server.use(
      http.post(
        `${TEST_API_URL}/agent_chat_message`,
        () => new HttpResponse(null, { status: 503 }),
      ),
    );
    const user = userEvent.setup();
    render(
      <I18nWrapper>
        <ChatProvider>
        <ChatJourney
          message="I need urgent support"
          previousAnswer="Your earlier support answer"
        />
      </ChatProvider>
      </I18nWrapper>,
    );

    await user.click(screen.getByRole("button", { name: "Start chat" }));

    expect(
      (
        await screen.findAllByText(
          /connection dropped before the response finished/i,
        )
      ).length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByRole("textbox", { name: "" })[0]).toHaveValue(
      "I need urgent support",
    );
    expect(
      screen.getAllByText("Your earlier support answer").length,
    ).toBeGreaterThan(0);
  });

  it("tells the user a timed-out turn took too long and restores the question", async () => {
    // #528: the turn hit the backend deadline before writing any answer.
    server.use(
      http.post(`${TEST_API_URL}/agent_chat_message`, () =>
        streamResponse([
          {
            type: "status",
            data: { phase: "session_started", sessionID: "session-123" },
          },
          { type: "error", data: { reason: "timeout" } },
        ]),
      ),
    );
    const user = userEvent.setup();
    render(
      <I18nWrapper>
        <ChatProvider>
          <ChatJourney message="Find urgent housing or food assistance available today" />
        </ChatProvider>
      </I18nWrapper>,
    );

    await user.click(screen.getByRole("button", { name: "Start chat" }));

    expect(
      (await screen.findAllByText(/that took too long/i)).length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByRole("textbox", { name: "" })[0]).toHaveValue(
      "Find urgent housing or food assistance available today",
    );
  });

  it("retries a turn that gave no answer with one tap", async () => {
    const questions: unknown[] = [];
    let turn = 0;
    server.use(
      http.post(`${TEST_API_URL}/agent_chat_message`, async ({ request }) => {
        questions.push(((await request.json()) as { message: string }).message);
        turn += 1;
        return streamResponse(
          turn === 1
            ? [
                {
                  type: "action_message",
                  data: { phase: "search", label: "Looking up", message: "Looking up 670111" },
                },
                { type: "error", data: { reason: "timeout" } },
              ]
            : [
                {
                  type: "action_message",
                  data: { phase: "search", label: "Searching", message: "Checking schemes" },
                },
                { type: "text", data: { text: "Here is help with rent." } },
              ],
        );
      }),
    );
    const user = userEvent.setup();
    render(
      <I18nWrapper>
        <ChatProvider>
          <ChatJourney message="Help me pay rent this month" />
        </ChatProvider>
      </I18nWrapper>,
    );

    await user.click(screen.getByRole("button", { name: "Start chat" }));
    // Nothing had streamed, so the card says no answer came, not that one stopped partway.
    expect((await screen.findAllByText("No answer came through")).length).toBeGreaterThan(0);
    expect(screen.queryByText("The answer stopped partway")).toBeNull();

    await user.click(screen.getAllByRole("button", { name: "Try again" })[0]);

    expect((await screen.findAllByText("Here is help with rent.")).length).toBeGreaterThan(0);
    expect(questions).toEqual(["Help me pay rent this month", "Help me pay rent this month"]);
    // The steps of the turn that failed are gone.
    expect(screen.getAllByText("How I found these (1 step)").length).toBeGreaterThan(0);
    expect(screen.queryByText("No answer came through")).toBeNull();
  });
});

describe("rating an answer that can't be saved (#561)", () => {
  it("says so, lets them try again, and keeps the chat working", async () => {
    const ratings: unknown[] = [];
    const questions: unknown[] = [];
    const replies = [
      () => HttpResponse.json({ success: false }, { status: 500 }),
      () => HttpResponse.error(),
      () => HttpResponse.json({ success: true }),
    ];
    server.use(
      http.post(`${TEST_API_URL}/agent_chat_message`, async ({ request }) => {
        questions.push(((await request.json()) as { message: string }).message);
        return streamResponse([
          {
            type: "action_message",
            data: { phase: "search", label: "Searching", message: "Checking schemes" },
          },
          {
            type: "status",
            data: { phase: "session_started", sessionID: "session-123" },
          },
          { type: "text", data: { text: `Answer ${questions.length}` } },
        ]);
      }),
      http.post(`${TEST_API_URL}/feedback`, async ({ request }) => {
        ratings.push(((await request.json()) as { rating: unknown }).rating);
        return replies[ratings.length - 1]();
      }),
    );
    const user = userEvent.setup();
    render(
      <I18nWrapper>
        <ChatProvider>
          <ChatJourney message="Help with school fees" />
        </ChatProvider>
      </I18nWrapper>,
    );
    await user.click(screen.getByRole("button", { name: "Start chat" }));
    await screen.findAllByText("Answer 1");
    const helpful = () => screen.getAllByRole("button", { name: "Helpful" })[0];

    for (const attempt of [1, 2]) {
      await user.click(helpful());
      await waitFor(() => expect(ratings).toHaveLength(attempt));
      // Once in each layout.
      expect(await screen.findAllByText("Rating not saved. Try again.")).toHaveLength(2);
      expect(helpful()).toHaveAttribute("aria-pressed", "false");
    }

    await user.type(screen.getAllByRole("textbox", { name: "" })[0], "And transport?{Enter}");
    await screen.findAllByText("Answer 2");
    expect(questions).toEqual(["Help with school fees", "And transport?"]);

    await user.click(helpful());
    await waitFor(() => expect(keptRating(1)).toBe("up"));
    expect(helpful()).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText("Rating not saved. Try again.")).toBeNull();
    expect(ratings).toEqual(["up", "up", "up"]);
  });

  it("keeps the last thumb they tapped when they leave the chat tab mid-save", async () => {
    const ratings: unknown[] = [];
    const finishSaving: (() => void)[] = [];
    server.use(
      http.post(`${TEST_API_URL}/agent_chat_message`, () =>
        streamResponse([
          {
            type: "action_message",
            data: { phase: "search", label: "Searching", message: "Checking schemes" },
          },
          {
            type: "status",
            data: { phase: "session_started", sessionID: "session-123" },
          },
          { type: "text", data: { text: "Here is help with transport." } },
        ]),
      ),
      http.post(`${TEST_API_URL}/feedback`, async ({ request }) => {
        ratings.push(((await request.json()) as { rating: unknown }).rating);
        await new Promise<void>((resolve) => finishSaving.push(resolve));
        return HttpResponse.json({ success: true });
      }),
    );
    const user = userEvent.setup();
    render(
      <I18nWrapper>
        <ChatProvider>
          <ChatJourney message="Help with transport" />
        </ChatProvider>
      </I18nWrapper>,
    );
    await user.click(screen.getByRole("button", { name: "Start chat" }));
    await screen.findAllByText("Here is help with transport.");
    // The phone layout's row is the second one. Only its tab can be left.
    const onPhone = (name: string) => screen.getAllByRole("button", { name })[1];

    await user.click(onPhone("Helpful"));
    await user.click(onPhone("Not helpful"));
    await waitFor(() => expect(finishSaving).toHaveLength(1));
    await user.click(screen.getByRole("tab", { name: "Schemes" }));
    await user.click(screen.getByRole("tab", { name: "Chat" }));
    expect(onPhone("Not helpful")).toHaveAttribute("aria-pressed", "true");
    await user.click(onPhone("Helpful"));
    await user.click(onPhone("Not helpful"));

    finishSaving[0]();
    await waitFor(() => expect(finishSaving).toHaveLength(2));
    finishSaving[1]();
    expect(await screen.findAllByText("Thank you.")).toHaveLength(2);
    expect(ratings).toEqual(["up", "down"]);
    expect(onPhone("Not helpful")).toHaveAttribute("aria-pressed", "true");
    expect(onPhone("Helpful")).toHaveAttribute("aria-pressed", "false");
  });
});

describe("how the town was found (#405)", () => {
  it("shows the postal code lookup as steps of its own, also when they arrive together", async () => {
    const errors = vi.spyOn(console, "error");
    const step = (code: string, params: object) => ({
      type: "action_message",
      data: { phase: "action_message", label: code, message: JSON.stringify(params), code, params },
    });
    server.use(
      http.post(`${TEST_API_URL}/agent_chat_message`, () =>
        streamResponse([
          // Two searches can run at once.
          step("postal.start", { postal_code: "670111" }),
          step("postal.start", { postal_code: "545078" }),
          step("postal.end", { postal_code: "670111", town: "BUKIT PANJANG" }),
          step("search.start", { query: "transport" }),
          step("search.end", { query: "transport", count: 3 }),
          { type: "text", data: { text: "Here is transport help." } },
        ]),
      ),
    );
    const user = userEvent.setup();
    render(
      <I18nWrapper>
        <ChatProvider>
          <ChatJourney message="Transport help near 670111" />
        </ChatProvider>
      </I18nWrapper>,
    );
    await user.click(screen.getByRole("button", { name: "Start chat" }));
    await screen.findAllByText("Here is transport help.");

    await user.click(screen.getAllByRole("button", { name: "How I found these (5 steps)" })[0]);

    expect(screen.getAllByText(/^Looking up postal code 670111 on OneMap/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/^Looking up postal code 545078 on OneMap/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("OneMap: 670111 is in Bukit Panjang.").length).toBeGreaterThan(0);
    expect(errors.mock.calls.filter(([text]) => String(text).includes("same key"))).toEqual([]);
  });
});

describe("phone numbers in an answer (#514)", () => {
  // A distinct question per test: chat-page de-duplicates first requests by their text.
  function renderAnswer(message: string, events: unknown[]) {
    server.use(
      http.post(`${TEST_API_URL}/agent_chat_message`, () =>
        streamResponse([
          // Real turns run a tool before answering; with no step the thinking phrase holds longer.
          {
            type: "action_message",
            data: { phase: "search", label: "Searching", message: "Checking schemes" },
          },
          {
            type: "status",
            data: { phase: "session_started", sessionID: "session-123" },
          },
          ...events,
        ]),
      ),
    );
    render(
      <I18nWrapper>
        <ChatProvider>
          <ChatJourney message={message} />
        </ChatProvider>
      </I18nWrapper>,
    );
  }

  it("asks the user to check the number on the official website", async () => {
    renderAnswer("How do I contact ComCare?", [
      { type: "text", data: { text: "Call the ComCare hotline at 1800 222 0000." } },
      { type: "check_numbers", data: {} },
    ]);

    await userEvent.setup().click(screen.getByRole("button", { name: "Start chat" }));

    expect(
      (await screen.findAllByText(/check phone numbers on the official website before calling/i))
        .length,
    ).toBeGreaterThan(0);
  });

  it("shows no note when the server does not flag the answer", async () => {
    renderAnswer("I need help with rent", [
      { type: "text", data: { text: "Here are two rental schemes." } },
    ]);

    await userEvent.setup().click(screen.getByRole("button", { name: "Start chat" }));

    expect((await screen.findAllByText("Here are two rental schemes.")).length).toBeGreaterThan(0);
    expect(screen.queryByText(/check phone numbers on the official website/i)).toBeNull();
  });
});
