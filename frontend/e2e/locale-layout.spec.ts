import { expect, test } from "@playwright/test";
import {
  FOLLOW_UP,
  LANDING_ANSWER,
  LANDING_QUERY,
  interceptLandingResultsJourney,
  waitForHydration,
} from "./fixtures/landing-results";

// Translations run much longer than English (the Tamil navbar tabs need over
// twice the width), so every language is checked at phone and desktop widths
// rather than trusting a layout tuned in English.
//
// The PR lane shares a 120s budget across all e2e specs, so it checks only
// Tamil, the widest language, at one phone and one desktop width on the
// densest pages. The nightly Chromium run sets LOCALE_LAYOUT_FULL=1 for every
// language, width and page.
const FULL = process.env.LOCALE_LAYOUT_FULL === "1";
const LOCALES = FULL ? (["en", "zh", "ta", "ms"] as const) : (["ta"] as const);
const WIDTHS = FULL ? [320, 390, 1024, 1280] : [390, 1280];
const PAGES = FULL
  ? [
      "/",
      "/about",
      "/contribute",
      "/catalog",
      "/feedback",
      "/schemes/family-care-fund",
      "/schemes/bright-start-support",
    ]
  : [
      "/",
      "/catalog",
      "/feedback",
      "/schemes/family-care-fund",
      "/schemes/bright-start-support",
    ];

// In the line under the home page search box.
const NOT_GOVERNMENT = {
  en: "Not a government service",
  zh: "并非政府服务",
  ta: "அரசாங்கச் சேவை அல்ல",
  ms: "Bukan perkhidmatan pemerintah",
};

const CHAT_LINE = {
  en: "Anonymous · Not a government service · AI can be wrong",
  zh: "匿名使用 · 非政府服务 · AI 可能出错",
  ta: "அரசாங்கச் சேவை அல்ல · பெயரின்றி · AI தவறு செய்யலாம்",
  ms: "Tanpa nama · Bukan khidmat pemerintah · AI boleh silap",
};

// Under `next dev` a route compiles on its first visit, and that compile can
// make the page still open reload itself and abort the next navigation.
// Compiling every page before a browser page is open keeps the hops between
// pages below clear of that race.
test.beforeAll(async ({ playwright }, testInfo) => {
  test.setTimeout(120_000);
  const request = await playwright.request.newContext({
    baseURL: testInfo.project.use.baseURL,
  });
  for (const path of PAGES) {
    expect((await request.get(path)).ok(), `GET ${path}`).toBe(true);
  }
  await request.dispose();
});

for (const locale of LOCALES) {
  test(`${locale}: pages fit the screen and the navbar never overlaps`, async ({
    page,
  }) => {
    test.setTimeout(120_000);
    await page.addInitScript((saved) => {
      localStorage.setItem("schemes-lang", saved);
    }, locale);

    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 800 });
      for (const path of PAGES) {
        await page.goto(path);
        await expect(page.locator("html")).toHaveAttribute(
          "lang",
          locale === "zh" ? "zh-Hans" : locale,
        );
        // The navbar measures its tabs in a ResizeObserver once the language
        // and fonts apply, then re-renders collapsed a frame later; measuring
        // before that sees the logo squeezed by tabs that are about to hide.
        await page.evaluate(async () => {
          await document.fonts.ready;
          await new Promise((done) =>
            requestAnimationFrame(() => requestAnimationFrame(done)),
          );
        });
        // Text only screen readers get isn't on screen, but Firefox would count it as spilling out of its link.
        await page.addStyleTag({ content: ".sr-only { display: none !important }" });

        const layout = await page.evaluate(() => {
          window.scrollTo(10_000, 0);
          const scrolledSideways = window.scrollX;
          window.scrollTo(0, 0);
          const nav = document.querySelector("header nav");
          const tabs = nav?.querySelector("ul");
          const shown =
            tabs && tabs.closest('[aria-hidden="true"]') === null
              ? tabs.getBoundingClientRect()
              : null;
          const language = nav?.querySelector('button[aria-haspopup]');
          const languageBox =
            language && (language as HTMLElement).offsetParent
              ? language.getBoundingClientRect()
              : null;
          // An element overflows when its scrollWidth exceeds its clientWidth
          // and its contents also leave its own box. scrollWidth rounds up and
          // clientWidth down, so glyph ink alone reads 2px over. It alone
          // over-reports in Firefox, which gives inline links a scrollWidth
          // but no clientWidth and counts end padding that wrapped text only
          // reaches into. The contents' box alone would count text a child
          // truncates with an ellipsis, which scrollWidth leaves out.
          const overflows = (el: Element) => {
            if (el.scrollWidth <= el.clientWidth + 4) return false;
            const range = document.createRange();
            range.selectNodeContents(el);
            const contents = range.getBoundingClientRect();
            const box = el.getBoundingClientRect();
            return contents.left < box.left - 1 || contents.right > box.right + 1;
          };
          // Fixed bars do not widen the page, so text spilling out of a button
          // or link has to be caught on the control itself.
          const clipped = [...document.querySelectorAll("button, a")]
            .filter(
              (el) =>
                (el as HTMLElement).offsetParent !== null && overflows(el),
            )
            .map((el) => (el.textContent ?? "").trim().slice(0, 40));
          // Rows of tabs or links that run past their own box without a scroll
          // container (the navbar keeps its hidden tabs out of the check).
          const spilled = [...document.querySelectorAll("nav *")]
            .filter((el) => {
              if (el.closest('[aria-hidden="true"]')) return false;
              if ((el as HTMLElement).offsetParent === null) return false;
              return (
                getComputedStyle(el).overflowX === "visible" && overflows(el)
              );
            })
            .map((el) => (el.textContent ?? "").trim().slice(0, 40));
          return {
            clipped,
            spilled,
            scrolledSideways,
            tabsRight: shown && shown.width > 0 ? shown.right : null,
            languageLeft: languageBox?.left ?? null,
          };
        });

        const where = `${path} at ${width}px`;
        if (path === "/" && width >= 390) {
          await expect(
            page.getByText(NOT_GOVERNMENT[locale]),
            `${where}: who runs the site shows without scrolling`,
          ).toBeInViewport({ ratio: 1 });
        }
        expect(layout.scrolledSideways, `${where} scrolls sideways`).toBe(0);
        expect(layout.clipped, `${where}: text spills out of a control`).toEqual(
          [],
        );
        expect(layout.spilled, `${where}: a row runs past its box`).toEqual(
          [],
        );
        if (layout.tabsRight !== null && layout.languageLeft !== null) {
          expect(
            layout.tabsRight,
            `${where}: navbar tabs run into the language menu`,
          ).toBeLessThanOrEqual(layout.languageLeft);
        }
      }
    }
  });
}

// Tamil has the longest words, and at 1024px the heading shares a row with the
// pickers and Search.
test("ta: a long filter name leaves Search on the screen", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("schemes-lang", "ta"));
  await page.setViewportSize({ width: 1024, height: 800 });
  await page.goto("/catalog?audience=Transnational+families%2FForeign+spouses");
  await expect(
    page.getByRole("heading", { level: 1, name: /வாழ்க்கைத்துணைகள்/ }),
  ).toBeVisible();
  await expect(
    page.getByRole("main").getByRole("link", { name: "திட்டங்களைத் தேடவும்" }),
  ).toBeInViewport({ ratio: 1 });
});

// A started chat has its own phone toolbar (chat and schemes tabs, New chat)
// and a results header, neither of which exists before the first search.
const CHAT_WIDTHS = FULL ? [320, 390] : [320];

for (const locale of LOCALES) {
  test(`${locale}: the phone chat toolbar and results header fit the screen`, async ({
    page,
  }) => {
    test.setTimeout(90_000);
    await interceptLandingResultsJourney(page);
    await page.addInitScript((saved) => {
      localStorage.setItem("schemes-lang", saved);
    }, locale);

    for (const width of CHAT_WIDTHS) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto("/");
      await waitForHydration(page.getByRole("textbox"));
      await page.getByRole("textbox").fill(LANDING_QUERY);
      await page.getByRole("textbox").press("Enter");

      const tabs = page.getByRole("tab").filter({ visible: true });
      await expect(tabs).toHaveCount(2);
      const chatLine = page
        .getByText(CHAT_LINE[locale], { exact: true })
        .filter({ visible: true });
      await expect(chatLine).toBeInViewport({ ratio: 1 });
      // A trial click fails if something covers the message box.
      await page.getByRole("textbox").click({ trial: true });

      // About what a small iPhone shows with Safari's bars open.
      await page.setViewportSize({ width: 375, height: 553 });
      await expect(
        page.getByText(FOLLOW_UP.label).filter({ visible: true }),
      ).toBeVisible();
      const answerRows = await page
        .getByText(LANDING_ANSWER)
        .filter({ visible: true })
        .last()
        .evaluate(async (answer) => {
          // The page's height animates to its new size.
          const main = answer.closest("main")!;
          await Promise.all(main.getAnimations().map((a) => a.finished));
          return (
            answer.closest(".overflow-y-auto")!.clientHeight /
            parseFloat(getComputedStyle(answer).lineHeight)
          );
        });
      expect(
        answerRows,
        "rows of an answer that fit on a short phone",
      ).toBeGreaterThanOrEqual(3);
      const lineRows = await chatLine.evaluate(
        (line) => line.clientHeight / parseFloat(getComputedStyle(line).lineHeight),
      );
      expect(
        Math.round(lineRows),
        "rows of small text under the message box",
      ).toBeLessThanOrEqual(locale === "ta" ? 2 : 1);
      await page.setViewportSize({ width, height: 800 });
      await tabs.nth(1).click();
      await expect(
        page.locator('a[href^="/schemes/"]').filter({ visible: true }).first(),
      ).toBeVisible();

      const overflowing = await page.evaluate(() => {
        // Screen-reader-only text is a 1px box that always measures as
        // overflowing, so it is taken out of the layout before measuring.
        document
          .querySelectorAll<HTMLElement>(".sr-only")
          .forEach((el) => (el.style.display = "none"));
        const toolbars = [...document.querySelectorAll('[role="tablist"]')]
          .filter((list) => !list.closest("header"))
          .map((list) => list.parentElement);
        const rows = [
          ...toolbars,
          ...document.querySelectorAll<HTMLElement>('[role="status"]'),
        ].filter((el): el is HTMLElement => !!el && el.offsetParent !== null);
        if (rows.length === 0) return ["no chat toolbar or results header found"];
        const offScreen = rows
          .flatMap((row) => [row, ...row.querySelectorAll<HTMLElement>("*")])
          .filter((el) => el.offsetParent !== null)
          .filter((el) => el.getBoundingClientRect().right > window.innerWidth + 1);
        // A card hides what runs past its edge, so a long label is measured
        // against its own box.
        const spilled = [
          ...document.querySelectorAll<HTMLElement>('a[href^="/schemes/"] *'),
        ].filter(
          (el) =>
            el.clientWidth > 0 &&
            getComputedStyle(el).overflowX === "visible" &&
            el.scrollWidth > el.clientWidth + 4,
        );
        return [...offScreen, ...spilled].map((el) =>
          (el.textContent ?? "").trim().slice(0, 40),
        );
      });
      expect(overflowing, `chat at ${width}px: text runs off the screen or out of its box`).toEqual([]);
    }
  });
}
