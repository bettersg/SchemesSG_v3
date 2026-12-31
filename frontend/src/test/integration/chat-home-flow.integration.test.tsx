import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useEffect, useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ChatHome from "@/components/chat/chat-home";
import { LanguageProvider } from "@/lib/landing-i18n";
import { ChatProvider, useChat } from "@/providers";
import {
  stubChatEnvironment,
  streamResponse,
} from "@/test/fixtures/chat-stream";
import { TEST_API_URL } from "@/test/mocks/handlers";
import { server } from "@/test/mocks/server";

vi.mock("@/lib/auth-gateway", () => ({
  getAuthToken: async () => "test-auth-token",
}));

const COMPOSER_PLACEHOLDER = "Ask a follow-up question…";

function renderChatHome() {
  return render(
    <LanguageProvider>
      <ChatProvider>
        <ChatHome />
      </ChatProvider>
    </LanguageProvider>,
  );
}

async function submitFromLanding(user: ReturnType<typeof userEvent.setup>) {
  await user.click(
    screen.getByRole("button", { name: "Financial Assistance" }),
  );
  await user.click(screen.getByRole("button", { name: "Search" }));
}

beforeEach(stubChatEnvironment);

describe("chat home", () => {
  it("keeps the chat view and its error when the first send fails", async () => {
    server.use(
      http.post(
        `${TEST_API_URL}/agent_chat_message`,
        () => new HttpResponse(null, { status: 503 }),
      ),
    );
    const user = userEvent.setup();
    renderChatHome();

    await submitFromLanding(user);

    // The rollback empties `messages` again; without ChatHome's latch the
    // landing screen swaps back in and takes this alert with it.
    expect((await screen.findAllByRole("alert")).length).toBeGreaterThan(0);
    expect(
      screen.getAllByPlaceholderText(COMPOSER_PLACEHOLDER).length,
    ).toBeGreaterThan(0);
    expect(
      screen.queryByRole("button", { name: "Search" }),
    ).not.toBeInTheDocument();

    // "New Chat" is the one path that clears the latch.
    await user.click(
      screen.getAllByRole("button", { name: "Start new chat" })[0],
    );
    await user.click(screen.getByRole("button", { name: "Confirm" }));

    expect(
      await screen.findByRole("button", { name: "Search" }),
    ).toBeInTheDocument();
  });

  it("says it is not a government service on the home page, and all through a chat", async () => {
    let answer!: () => void;
    server.use(
      http.post(`${TEST_API_URL}/agent_chat_message`, async () => {
        await new Promise<void>((resolve) => (answer = resolve));
        return streamResponse([{ type: "text", data: { text: "Here is the financial support." } }]);
      }),
    );
    // The phone and desktop layouts are both in the page, so each line is there twice.
    const expectChatNotices = () => {
      expect(screen.getAllByText("Anonymous · No personal data stored")).toHaveLength(2);
      expect(
        screen.getAllByText(/Not a government service\. AI answers can be wrong, so check with the official source\.$/),
      ).toHaveLength(2);
    };
    renderChatHome();
    expect(screen.getByText("Run by volunteers. Not a government service.")).toBeInTheDocument();

    await submitFromLanding(userEvent.setup());
    await waitFor(() => expect(answer).toBeDefined());
    expectChatNotices();

    answer();
    await screen.findAllByText("Here is the financial support.");
    expectChatNotices();
  });

  it("claims a follow-up send before its response starts so a retry cannot abort it", async () => {
    let chatRequests = 0;
    let releaseFollowUp!: () => void;
    const followUpGate = new Promise<void>((resolve) => {
      releaseFollowUp = resolve;
    });
    server.use(
      http.post(`${TEST_API_URL}/agent_chat_message`, async () => {
        chatRequests += 1;
        if (chatRequests === 1) {
          return streamResponse([
            { type: "text", data: { text: "Here is the financial support." } },
          ]);
        }
        // Headers stay pending, standing in for a slow connection.
        await followUpGate;
        return streamResponse([
          { type: "text", data: { text: "Here is the housing support." } },
        ]);
      }),
    );
    const user = userEvent.setup();
    renderChatHome();

    await submitFromLanding(user);
    await screen.findAllByText("Here is the financial support.");

    // The first turn is done, so the composer is live again — this is the send
    // whose in-flight window used to be unguarded.
    await user.type(
      screen.getAllByPlaceholderText(COMPOSER_PLACEHOLDER)[0],
      "what about housing{Enter}",
    );
    await waitFor(() => expect(chatRequests).toBe(2));

    // In flight but not a byte of the response yet: the send has to be claimed
    // synchronously, otherwise a second one starts and aborts this request,
    // stranding its user message with no reply.
    for (const composer of screen.getAllByPlaceholderText(
      COMPOSER_PLACEHOLDER,
    )) {
      expect(composer).toBeDisabled();
    }
    await user.type(
      screen.getAllByPlaceholderText(COMPOSER_PLACEHOLDER)[0],
      "and transport{Enter}",
    );
    expect(chatRequests).toBe(2);

    releaseFollowUp();

    expect(
      (await screen.findAllByText("Here is the housing support.")).length,
    ).toBeGreaterThan(0);
    expect(chatRequests).toBe(2);
  });

  it("sends the scheme a message is about, again after a failure, and not with the next message", async () => {
    const scheme = { id: "taxi", name: "Taxi Subsidy Scheme" };
    // What the search box at the end of a scheme page leaves behind.
    sessionStorage.setItem("userMessages", JSON.stringify([{ type: "user", text: "like this but higher", scheme }]));
    const bodies: unknown[] = [];
    server.use(
      http.post(`${TEST_API_URL}/agent_chat_message`, async ({ request }) => {
        bodies.push(await request.json());
        return bodies.length === 1
          ? new HttpResponse(null, { status: 503 })
          : streamResponse([{ type: "text", data: { text: `Answer ${bodies.length}` } }]);
      }),
    );
    const user = userEvent.setup();
    renderChatHome();
    const composer = () => screen.getAllByPlaceholderText(COMPOSER_PLACEHOLDER)[0];

    // The words come back to edit after the failure, still about that scheme.
    await screen.findAllByRole("alert");
    await user.type(composer(), " subsidies{Enter}");
    await screen.findAllByText("Answer 2");
    expect(screen.getAllByRole("link", { name: scheme.name })[0]).toHaveAttribute("href", "/schemes/taxi");
    await user.type(composer(), "and for seniors?{Enter}");
    await screen.findAllByText("Answer 3");

    expect(bodies).toEqual([
      { message: "like this but higher", schemeID: "taxi" },
      expect.objectContaining({ message: "like this but higher subsidies", schemeID: "taxi" }),
      expect.not.objectContaining({ schemeID: expect.anything() }),
    ]);
  });

  describe("when the visitor leaves the chat and comes back", () => {
    let visit: (page: "chat" | "scheme") => void;
    let chat: ReturnType<typeof useChat>;
    function Site() {
      const [page, setPage] = useState<"chat" | "scheme">("chat");
      const state = useChat();
      useEffect(() => {
        visit = (next) => act(() => setPage(next));
        chat = state;
      });
      return page === "chat" ? <ChatHome /> : null;
    }
    const scheme = { id: "taxi", name: "Taxi Subsidy Scheme" };
    const open = (...messages: object[]) => {
      sessionStorage.setItem("userMessages", JSON.stringify(messages));
      render(
        <LanguageProvider>
          <ChatProvider>
            <Site />
          </ChatProvider>
        </LanguageProvider>,
      );
    };

    it("still knows the scheme of a message that failed", async () => {
      const bodies: unknown[] = [];
      server.use(
        http.post(`${TEST_API_URL}/agent_chat_message`, async ({ request }) => {
          bodies.push(await request.json());
          return bodies.length === 1
            ? new HttpResponse(null, { status: 503 })
            : streamResponse([{ type: "text", data: { text: "Found some." } }]);
        }),
      );
      open({ type: "user", text: "like this", scheme });
      await screen.findAllByRole("alert");
      visit("scheme");
      visit("chat");

      await userEvent.setup().click(await screen.findByRole("button", { name: "Search" }));
      await screen.findAllByText("Found some.");

      expect(bodies[1]).toMatchObject({ message: "like this", schemeID: "taxi" });
    });

    it("drops the answer they left, and answers the question they came back with", async () => {
      const answer = new Map<string, () => void>();
      server.use(
        http.post(`${TEST_API_URL}/agent_chat_message`, async ({ request }) => {
          const { message } = (await request.json()) as { message: string };
          await new Promise<void>((resolve) => answer.set(message, resolve));
          return streamResponse([{ type: "text", data: { text: `Answer to ${message}` } }]);
        }),
      );
      open({ type: "user", text: "rent" });
      await waitFor(() => expect(answer.has("rent")).toBe(true));
      visit("scheme");
      act(() => chat.setMessages((messages) => [...messages, { type: "user", text: "taxis", scheme }]));
      visit("chat");
      await waitFor(() => expect(answer.has("taxis")).toBe(true));

      answer.get("rent")!();
      answer.get("taxis")!();
      await screen.findAllByText("Answer to taxis");

      expect(chat.messages.map((message) => message.text)).toEqual(["rent", "taxis", "Answer to taxis"]);
      for (const composer of screen.getAllByPlaceholderText(COMPOSER_PLACEHOLDER)) expect(composer).toBeEnabled();
    });
  });

  it("does not send the scheme with a suggestion that replaces a failed message", async () => {
    sessionStorage.setItem(
      "userMessages",
      JSON.stringify([
        { type: "user", text: "help" },
        { type: "bot", text: "Here." },
        { type: "user", text: "like this", scheme: { id: "taxi", name: "Taxi Subsidy Scheme" } },
      ]),
    );
    sessionStorage.setItem("quickReplies", JSON.stringify([{ label: "Legal aid", value: "How do I get legal aid?" }]));
    const bodies: unknown[] = [];
    server.use(
      http.post(`${TEST_API_URL}/agent_chat_message`, async ({ request }) => {
        bodies.push(await request.json());
        return bodies.length === 1
          ? new HttpResponse(null, { status: 503 })
          : streamResponse([{ type: "text", data: { text: "Legal aid is here." } }]);
      }),
    );
    const user = userEvent.setup();
    renderChatHome();
    await screen.findAllByRole("alert");

    await user.click((await screen.findAllByRole("button", { name: /Legal aid/ }))[0]);
    await user.type(screen.getAllByPlaceholderText(COMPOSER_PLACEHOLDER)[0], "{Enter}");
    await screen.findAllByText("Legal aid is here.");

    expect(bodies[1]).toEqual({ message: "How do I get legal aid?" });
  });
});
