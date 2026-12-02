import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import path from "node:path";
import { interceptChatStreamScenarios } from "./fixtures/chat-resilience";
import {
  FOLLOW_UP,
  LANDING_ANSWER,
  LANDING_QUERY,
  LANDING_RESULT_EVENTS,
  waitForHydration,
} from "./fixtures/landing-results";

// thinking-phrases.ts uses Lingui macros, which only Next and Vitest compile,
// so the phrases come from the English catalog.
const THINKING_PHRASES = readFileSync(
  path.join(__dirname, "../src/locales/en/messages.po"),
  "utf8",
)
  .split(/\r?\n\r?\n/)
  .filter((entry) => entry.includes("#: src/components/chat/thinking-phrases.ts"))
  .map((entry) => JSON.parse(entry.match(/^msgid (".*")$/m)?.[1] ?? '""') as string)
  .filter(Boolean);

// Any of the 20 can open the rotation, so match the set rather than an index.
// See thinkingPhraseOrder: pinning an opener meant every send showed the same
// words, because the dwell floor outlasts a healthy backend's first status step.
const ANY_PHRASE = new RegExp(
  `^(${THINKING_PHRASES.map((phrase) =>
    phrase.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"),
  ).join("|")})$`,
);
const REAL_STEP_LABEL = "Matching support schemes";

// Every locator below is filtered to visible matches: the chat page renders the
// message list twice — desktop split layout and mobile tab panel — so on a
// desktop viewport each match has a display:none twin. Same filter the rest of
// the suite uses.

// A bare aria-live span, not role="status": the schemes panel owns the page's
// only status role ("Finding the best schemes..."), and a second one makes every
// bare getByRole("status") in this suite and in dev-smoke ambiguous while a
// response is in flight.
const LIVE_REGION = 'span[aria-live="polite"][aria-atomic="true"]';

test("thinking indicator appears before the agent sends anything at all", async ({
  page,
}) => {
  // No events, ever: the stream opens and stays silent. This is the window the
  // indicator used to sit out — it was gated on a chunk or a status step
  // arriving, and the agent's first status event only fires once it decides to
  // call a tool.
  await interceptChatStreamScenarios(page, [{ events: [], finish: "hold" }]);

  await page.goto("/");
  await waitForHydration(page.getByRole("textbox"));
  await page.getByRole("textbox").fill(LANDING_QUERY);
  await page.getByRole("button", { name: "Search" }).click();

  await expect(
    page.getByText(ANY_PHRASE).filter({ visible: true }),
  ).toBeVisible();
  // One stable announcement rather than 20 rotating decorative phrases.
  await expect(
    page.locator(LIVE_REGION).filter({ visible: true }),
  ).toHaveText("Working on your answer");
});

// The suite runs reduced-motion by default, which pins the rotation to its first
// phrase — correct behaviour, and what the test above exercises, but the index
// can never advance, so the clamp below would pass with or without the fix. This
// block is the one place motion has to be real.
test.describe("with motion enabled", () => {
  test.use({ contextOptions: { reducedMotion: "no-preference" } });

  test("a real status step replaces the placeholder mid-rotation without blanking the row", async ({
    page,
  }) => {
    await interceptChatStreamScenarios(page, [
      {
        events: [
          {
            type: "status",
            data: { phase: "session_started", sessionID: "e2e-session" },
          },
          {
            // Longer than the rotation's maximum dwell (3200ms), so the phrase
            // index is guaranteed to have advanced past 0 before the real label
            // arrives and the word list shrinks to a single entry.
            delayMs: 4000,
            type: "action_message",
            data: {
              label: REAL_STEP_LABEL,
              message:
                "Compared trusted schemes with the stated household need.",
            },
          },
        ],
        finish: "hold",
      },
    ]);

    await page.goto("/");
    await waitForHydration(page.getByRole("textbox"));
    await page.getByRole("textbox").fill(LANDING_QUERY);
    await page.getByRole("button", { name: "Search" }).click();

    await expect(
      page.getByText(ANY_PHRASE).filter({ visible: true }),
    ).toBeVisible();
    await expect(
      page.locator(LIVE_REGION).filter({ visible: true }),
    ).toHaveText(REAL_STEP_LABEL, { timeout: 10_000 });

    // Two nodes: the live region and the visible row. Without the index clamp
    // in WordRotate the stale index reads past the end of the one-entry list,
    // the row renders empty, and this count drops to 1.
    await expect(
      page.getByText(REAL_STEP_LABEL).filter({ visible: true }),
    ).toHaveCount(2);
  });

  test("the streamed reply stays put when the stream finishes (#515)", async ({
    page,
  }) => {
    const { tops } = await sampleReplyAcrossDone(page, LANDING_ANSWER);

    expect(Math.max(...tops) - Math.min(...tops)).toBeLessThan(2);
  });

  test("a long reply glides up to make room for the follow-ups instead of snapping (#515)", async ({
    page,
  }) => {
    // Taller than the viewport, so the list is pinned to the bottom when the
    // notice, actions, and follow-up chips arrive and it has to scroll for them.
    const longAnswer = Array.from(
      { length: 30 },
      (_, i) => `Paragraph ${i + 1} about household support.`,
    ).join("\n\n");
    const { tops, sawJumpButton, distanceFromBottom } =
      await sampleReplyAcrossDone(page, "Paragraph 1 about", longAnswer);

    const travel = Math.max(...tops) - Math.min(...tops);
    const biggestFrame = Math.max(
      ...tops.slice(1).map((top, i) => Math.abs(top - tops[i])),
    );
    expect(travel).toBeGreaterThan(50);
    // An instant snap moves the whole distance in one frame.
    expect(biggestFrame).toBeLessThan(travel / 2);
    // Scrolling for the user must not read as the user scrolling away.
    expect(sawJumpButton).toBe(false);
    expect(distanceFromBottom).toBeLessThan(2);
  });
});

/**
 * Sends the landing query with `done` held back, then samples the reply's top
 * edge every frame from the streamed state until the follow-ups have settled.
 * The reply element is replaced on `done`, so it is looked up again each frame.
 */
async function sampleReplyAcrossDone(
  page: Page,
  marker: string,
  answer?: string,
) {
  // `answer` replaces the fixture's text chunks with one chunk of its own.
  let replacedText = false;
  const events = LANDING_RESULT_EVENTS.flatMap((event) => {
    if (event.type === "done") return [{ ...event, delayMs: 1500 }];
    if (!answer || event.type !== "text") return [event];
    if (replacedText) return [];
    replacedText = true;
    return [{ ...event, data: { blockIndex: 0, chunk: answer } }];
  });
  await interceptChatStreamScenarios(page, [{ events, finish: "complete" }]);

  await page.goto("/");
  await waitForHydration(page.getByRole("textbox"));
  await page.getByRole("textbox").fill(LANDING_QUERY);
  await page.getByRole("button", { name: "Search" }).click();
  await expect(
    page.getByText(marker, { exact: false }).filter({ visible: true }),
  ).toBeVisible();
  await page.waitForTimeout(400); // let the streaming entrance settle

  const result = await page.evaluate(async (text) => {
    const visible = (node: Element) => (node as HTMLElement).offsetParent !== null;
    const tops: number[] = [];
    let sawJumpButton = false;
    const end = performance.now() + 2500;
    while (performance.now() < end) {
      const el = [...document.querySelectorAll(".markdown-content")].find(
        (node) => node.textContent?.includes(text) && visible(node),
      );
      if (el) tops.push(el.getBoundingClientRect().top);
      sawJumpButton ||= [
        ...document.querySelectorAll('[aria-label="Scroll to latest"]'),
      ].some(visible);
      await new Promise(requestAnimationFrame);
    }
    const list = [...document.querySelectorAll(".thin-scrollbar")].find(visible);
    const distanceFromBottom = list
      ? list.scrollHeight - list.scrollTop - list.clientHeight
      : NaN;
    return { tops, sawJumpButton, distanceFromBottom };
  }, marker);

  await expect(
    page.getByRole("button", { name: FOLLOW_UP.label }).filter({ visible: true }),
  ).toBeVisible();
  return result;
}
