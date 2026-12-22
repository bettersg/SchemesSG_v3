import { expect, type Page } from "@playwright/test";
import { interceptChatStreamScenarios } from "./chat-resilience";
import {
  FOLLOW_UP,
  LANDING_ANSWER,
  LANDING_QUERY,
  LANDING_RESULT_EVENTS,
  waitForHydration,
} from "./landing-results";

// #515 checks. Both layouts render the same message list, so each check runs
// once: stays-put on desktop, the glide on mobile, where replies overflow
// sooner. Both need motion enabled: reduced motion hides the fade replay and
// the smooth scroll.

/** The streamed reply stays put when the stream finishes. */
export async function expectReplyStaysPut(page: Page) {
  const { tops } = await sampleReplyAcrossDone(page, LANDING_ANSWER);

  expect(Math.max(...tops) - Math.min(...tops)).toBeLessThan(2);
}

/** A reply taller than the screen glides up for the follow-ups, not snaps. */
export async function expectLongReplyGlides(page: Page) {
  // Pinned to the bottom when the notice, actions, and follow-up chips arrive,
  // so the list has to scroll for them.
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
}

/**
 * Sends the landing query with `done` held back, then samples the reply's top
 * edge every frame from the streamed state until the follow-ups have settled.
 * The reply element is replaced on `done`, so it is looked up again each frame.
 *
 * Sampling runs in the page from the click onward, so `done` only needs a
 * short hold. The suite runs under a 120s CI budget; keep this lean.
 */
async function sampleReplyAcrossDone(
  page: Page,
  marker: string,
  answer?: string,
) {
  // `answer` replaces the fixture's text chunks with one chunk of its own.
  let replacedText = false;
  const events = LANDING_RESULT_EVENTS.flatMap((event) => {
    if (event.type === "done") return [{ ...event, delayMs: 700 }];
    if (!answer || event.type !== "text") return [event];
    if (replacedText) return [];
    replacedText = true;
    return [{ ...event, data: { blockIndex: 0, chunk: answer } }];
  });
  await interceptChatStreamScenarios(page, [{ events, finish: "complete" }]);

  await page.goto("/");
  await waitForHydration(page.getByRole("textbox"));
  await page.getByRole("textbox").fill(LANDING_QUERY);
  await page.getByRole("button", { name: "Search", exact: true }).click();

  const result = await page.evaluate(
    async ({ text, followUp }) => {
      // Chat renders twice (desktop split, mobile tabs); one copy is display:none.
      const visible = (node: Element) =>
        (node as HTMLElement).offsetParent !== null;
      const anyVisible = (selector: string) =>
        [...document.querySelectorAll(selector)].some(visible);
      const reply = () =>
        [...document.querySelectorAll(".markdown-content")].find(
          (node) => node.textContent?.includes(text) && visible(node),
        );
      const frame = () => new Promise(requestAnimationFrame);
      const deadline = performance.now() + 8000;

      while (!reply() && performance.now() < deadline) await frame();
      await new Promise((resolve) => setTimeout(resolve, 250)); // streaming entrance
      const sampledWhileStreaming = anyVisible('[aria-label="Stop generating"]');

      const tops: number[] = [];
      let sawJumpButton = false;
      let followUpAt: number | null = null;
      while (performance.now() < deadline) {
        const el = reply();
        if (el) tops.push(el.getBoundingClientRect().top);
        sawJumpButton ||= anyVisible('[aria-label="Scroll to latest"]');
        // Chips are labelled "<label>: <value>".
        const followUpShown = anyVisible(`[aria-label^="${followUp}:"]`);
        if (followUpAt === null && followUpShown) followUpAt = performance.now();
        // Long enough for the smooth scroll to the follow-ups to finish.
        if (followUpAt !== null && performance.now() - followUpAt > 700) break;
        await frame();
      }
      const list = [...document.querySelectorAll(".thin-scrollbar")].find(visible);
      const distanceFromBottom = list
        ? list.scrollHeight - list.scrollTop - list.clientHeight
        : NaN;
      return { tops, sawJumpButton, distanceFromBottom, sampledWhileStreaming };
    },
    { text: marker, followUp: FOLLOW_UP.label },
  );

  // Guards against a slow runner passing vacuously by sampling after `done`.
  expect(result.sampledWhileStreaming).toBe(true);
  await expect(
    page.getByRole("button", { name: FOLLOW_UP.label }).filter({ visible: true }),
  ).toBeVisible();
  return result;
}
