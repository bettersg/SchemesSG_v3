import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import ChatMessageList from "./chat-message-list";
import type { Message } from "@/providers";
import { THINKING_PHRASES } from "./thinking-phrases";
import { I18nWrapper } from "@/test/i18n-wrapper";
import { i18n } from "@lingui/core";
import { activateLocale } from "@/i18n/lingui";

// The spinner is a canvas/wasm Lottie player with nothing to assert on, and
// letting it fetch its animation would trip the suite's unhandled-request guard.
vi.mock("@lottiefiles/dotlottie-react", () => ({
  DotLottieReact: () => <div data-testid="chat-spinner" />,
  // ChatSpinner calls this at module scope to point the player at the
  // self-hosted wasm runtime; the mock has to carry it or the import throws.
  setWasmUrl: () => {},
}));

const userTurn = [{ type: "user" as const, text: "i need help with preschool fees" }];

/**
 * The row announces through a bare aria-live span, deliberately not role="status"
 * — the schemes panel owns the page's only status role, and a second one makes
 * every bare getByRole("status") in the e2e and dev-smoke suites ambiguous.
 */
const politeLiveRegion = () =>
  document.querySelector('[aria-live="polite"][aria-atomic="true"]');

/**
 * Any of the 20 phrases can open the rotation, so the assertions match the set
 * rather than a fixed index — see thinkingPhraseOrder.
 */
const ANY_PHRASE = new RegExp(
  `^(${THINKING_PHRASES.map((phrase) =>
    i18n._(phrase).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"),
  ).join("|")})$`,
);

describe("ChatMessageList", () => {
  it("shows the thinking indicator the moment generation starts, with no stream data yet", () => {
    // This is the regression guard for the original bug: the indicator used to
    // wait for the first status step or text chunk to arrive over the network.
    render(
      <I18nWrapper>
        <ChatMessageList
        messages={userTurn}
        streamingBlocks={[]}
        statusSteps={[]}
        isGenerating
      />
      </I18nWrapper>,
    );

    expect(politeLiveRegion()).toHaveTextContent("Working on your answer");
    expect(screen.getByText(ANY_PHRASE)).toBeInTheDocument();
    expect(screen.getByTestId("chat-spinner")).toBeInTheDocument();
  });

  it("announces a real status step instead of the placeholder once one arrives", () => {
    render(
      <I18nWrapper>
        <ChatMessageList
        messages={userTurn}
        streamingBlocks={[]}
        statusSteps={[
          { id: "1", label: "Searching schemes", message: "Searched for preschool fees" },
        ]}
        isGenerating
      />
      </I18nWrapper>,
    );

    expect(politeLiveRegion()).toHaveTextContent("Searching schemes");
    expect(screen.queryByText(ANY_PHRASE)).not.toBeInTheDocument();
  });

  it("shows the steps accordion above streamed text, where the finished message keeps it", () => {
    // #515: the live row vanished on the first chunk and the accordion was
    // inserted above the text on `done`, pushing the reply down.
    render(
      <I18nWrapper>
        <ChatMessageList
        messages={userTurn}
        streamingBlocks={["Here are some schemes that may help."]}
        statusSteps={[
          { id: "1", label: "Searching schemes", message: "Searched for preschool fees" },
        ]}
        isGenerating
      />
      </I18nWrapper>,
    );

    expect(screen.getByText(/How I found these/)).toBeInTheDocument();
    expect(screen.queryByTestId("chat-spinner")).not.toBeInTheDocument();
  });

  it("keeps the steps accordion open when the streamed reply commits", async () => {
    const steps = [
      { id: "1", label: "Searching schemes", message: "Searched for preschool fees" },
    ];
    const reply = "Here are some schemes that may help.";
    const { rerender } = render(
      <I18nWrapper>
        <ChatMessageList
        messages={userTurn}
        streamingBlocks={[reply]}
        statusSteps={steps}
        isGenerating
      />
      </I18nWrapper>,
    );
    await userEvent.click(screen.getByText(/How I found these/));
    expect(screen.getByText(steps[0].message)).toBeVisible();

    // `done`: the reply moves into messages, carrying the same steps.
    rerender(
      <I18nWrapper>
        <ChatMessageList
        messages={[...userTurn, { type: "bot", text: reply, statusSteps: steps }]}
        streamingBlocks={[]}
        statusSteps={[]}
      />
      </I18nWrapper>,
    );
    expect(screen.getByText(steps[0].message)).toBeVisible();
  });

  it("does not bring the placeholder back once the answer is streaming", () => {
    // The reported bug: isGenerating stays true until the `done` event, so the
    // placeholder reappeared above the streamed text and sat there until the
    // quick replies showed up. This is that exact state — text on screen, no
    // steps, still generating.
    render(
      <I18nWrapper>
        <ChatMessageList
        messages={userTurn}
        streamingBlocks={["Here are some schemes that may help."]}
        statusSteps={[]}
        isGenerating
      />
      </I18nWrapper>,
    );

    expect(screen.queryByText(ANY_PHRASE)).not.toBeInTheDocument();
    expect(screen.queryByTestId("chat-spinner")).not.toBeInTheDocument();
    expect(
      screen.getByText("Here are some schemes that may help."),
    ).toBeInTheDocument();
  });

  it("hides the indicator when nothing is generating", () => {
    render(
      <I18nWrapper>
        <ChatMessageList
        messages={[...userTurn, { type: "bot", text: "Here is what I found." }]}
        streamingBlocks={[]}
        statusSteps={[]}
      />
      </I18nWrapper>,
    );

    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByText(ANY_PHRASE)).not.toBeInTheDocument();
  });

  const tableReply = [
    "| Programme | Main support |",
    "|---|---|",
    "| **Work Start** | Coaching, 10~20 hours or 30~40 hours |",
  ].join("\n");

  it.each([
    {
      state: "streaming",
      props: { messages: userTurn, streamingBlocks: [tableReply], isGenerating: true },
    },
    {
      state: "finished",
      props: {
        messages: [...userTurn, { type: "bot" as const, text: tableReply }],
        streamingBlocks: [],
      },
    },
  ])("shows a Markdown table as a table in a $state reply (#527)", ({ props }) => {
    render(
      <I18nWrapper>
        <ChatMessageList {...props} />
      </I18nWrapper>,
    );

    expect(
      within(screen.getByRole("table")).getAllByRole("columnheader").map((th) => th.textContent),
    ).toEqual(["Programme", "Main support"]);
    expect(screen.getByRole("cell", { name: "Work Start" })).toBeInTheDocument();
    expect(
      screen.getByRole("cell", { name: "Coaching, 10~20 hours or 30~40 hours" }),
    ).toBeInTheDocument();
  });

  it.each([
    "Apply at https://example.test/apply.",
    "申请网址：https://example.test/apply，查询电话请看官网。",
    "Mohon di **https://example.test/apply**.",
    "https://example.test/apply என்ற முகவரியில் விண்ணப்பிக்கவும்.",
    "|Scheme|Website|\n|---|---|\n|Care Grant|https://example.test/apply|",
    "See the [scheme page](https://example.test/apply).",
  ])("opens a web address in a new tab, without the words around it (#527, #565): %s", (reply) => {
    render(
      <I18nWrapper>
        <ChatMessageList
          messages={[...userTurn, { type: "bot", text: reply }]}
          streamingBlocks={[]}
        />
      </I18nWrapper>,
    );

    const link = screen.getByRole("link", { name: /^(https:\/\/example\.test\/apply|scheme page)\s?\(opens in a new tab\)$/ });
    expect(link).toHaveAttribute("href", "https://example.test/apply");
    expect(link).toHaveAttribute("target", "_blank");
  });

  it("makes a phone number in an answer callable, in the same tab", () => {
    render(
      <I18nWrapper>
        <ChatMessageList
          messages={[...userTurn, { type: "bot", text: "Call 6123 4567." }]}
          streamingBlocks={[]}
        />
      </I18nWrapper>,
    );

    const link = screen.getByRole("link", { name: "6123 4567" });
    expect(link).toHaveAttribute("href", "tel:61234567");
    expect(link).not.toHaveAttribute("target");
  });

  describe("emergency numbers in an answer (#574)", () => {
    const renderAnswer = (text: string) =>
      render(
        <I18nWrapper>
          <ChatMessageList
            messages={[...userTurn, { type: "bot", text }]}
            streamingBlocks={[]}
          />
        </I18nWrapper>,
      );
    const phoneLinks = () =>
      screen.queryAllByRole("link").map((link) => link.getAttribute("href"));

    afterEach(() => act(() => activateLocale("en")));

    it.each([
      ["en", "If you feel unsafe, call **999**.", "In immediate danger, call 999 for the police or 995 for an ambulance or fire."],
      ["en", "After a bad fall, call **995**.", "In immediate danger, call 999 for the police or 995 for an ambulance or fire."],
      ["zh", "如有即时危险，请拨打999。", "如正面临危险，请拨打 999 报警，或拨打 995 呼叫救护车或消防。"],
      ["ms", "Jika anda dalam bahaya, hubungi 999.", "Jika anda dalam bahaya sekarang, hubungi 999 untuk polis atau 995 untuk ambulans atau kebakaran."],
      ["ta", "ஆபத்து என்றால் 999-ஐ அழைக்கவும்.", "உடனடி ஆபத்தில் இருந்தால், காவல்துறைக்கு 999, ஆம்புலன்ஸ் அல்லது தீயணைப்புக்கு 995 என்ற எண்ணை அழைக்கவும்."],
    ] as const)("shows both under an answer that gives one (%s: %s)", async (locale, answer, line) => {
      await activateLocale(locale);
      renderAnswer(answer);

      expect(screen.getByText((_, element) => element?.tagName === "P" && element.textContent === line)).toBeInTheDocument();
      expect(phoneLinks()).toEqual(["tel:999", "tel:995"]);
    });

    it.each([
      "Call **999** for the police or **995** for an ambulance.",
      "Here are two rental schemes that may help.",
      "The grant pays $995 a month, up to $1,995. Apply at Blk 999 Jurong West.",
    ])("adds nothing under: %s", (answer) => {
      renderAnswer(answer);

      expect(phoneLinks()).toEqual([]);
    });
  });

  describe("asking whether an answer helped (#561)", () => {
    const question = "Was this answer helpful?";
    const bot = (text: string) => ({ type: "bot" as const, text });
    const renderChat = (...messages: Message[]) =>
      render(
        <I18nWrapper>
          <ChatMessageList messages={messages} streamingBlocks={[]} />
        </I18nWrapper>,
      );

    it("asks only under the newest answer", () => {
      renderChat(...userTurn, bot("First answer."), ...userTurn, bot("Newest answer."));

      const rows = screen.getAllByRole("group").map((row) => row.getAttribute("aria-label"));
      expect(rows).toEqual(["Response actions", question]);
      expect(screen.getAllByText(question)).toHaveLength(1);
      expect(screen.getAllByRole("button", { name: "Helpful" })).toHaveLength(2);
    });

    it.each([
      ["the newest answer", [bot("If you are in danger, call **999**.")]],
      ["an earlier answer", [bot("Call 999 or 995."), ...userTurn, bot("Here is help with rent.")]],
      ["a grieving person's answer", [bot("I'm so sorry about your dad. You can call SOS at 1767.")]],
    ])("never asks once %s gives an emergency or crisis number, but keeps the icons", (_, messages) => {
      renderChat(...userTurn, ...messages);

      expect(screen.queryByText(question)).toBeNull();
      expect(screen.getAllByRole("button", { name: "Helpful" })).not.toHaveLength(0);
    });

    it.each([
      ["999 is part of an amount", [...userTurn, bot("The grant pays $999 a month.")]],
      ["only the person wrote it", [{ type: "user" as const, text: "Should I call 999?" }, bot("Here is help with rent.")]],
    ])("still asks when %s", (_, messages) => {
      renderChat(...messages);

      expect(screen.getByText(question)).toBeInTheDocument();
    });
  });
});
