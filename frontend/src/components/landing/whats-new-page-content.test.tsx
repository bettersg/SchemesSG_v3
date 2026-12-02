import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { TEST_API_URL } from "@/test/mocks/handlers";
import { server } from "@/test/mocks/server";
import { LanguageProvider } from "@/lib/landing-i18n";
import { readWhatsNewSeen, type WhatsNew } from "@/lib/whats-new";
import WhatsNewPageContent from "./whats-new-page-content";

const data: WhatsNew = {
  updates: [
    {
      tag: "v2.0.0",
      published_at: "2099-01-02T00:00:00Z",
      entries: [
        {
          kind: "new",
          title: { en: "Ask in your own language", zh: "用您的语言提问" },
          body: {
            en: "Type in Chinese and get a reply in Chinese.",
            zh: "用中文输入。",
          },
          refs: [465],
        },
      ],
    },
  ],
  new_schemes: [
    {
      scheme_id: "abc",
      scheme: "Eldercare Respite Grant",
      agency: "AIC",
      summary: "Short breaks for caregivers.",
      created_at: "2026-11-20T03:00:00+00:00",
    },
  ],
};

function serve(...responses: (WhatsNew | number)[]) {
  let calls = 0;
  server.use(
    http.get(`${TEST_API_URL}/whats_new`, () => {
      const next = responses[Math.min(calls++, responses.length - 1)];
      return typeof next === "number"
        ? new HttpResponse(null, { status: next })
        : HttpResponse.json(next);
    }),
  );
  return () => calls;
}

function switchTo(locale: string) {
  localStorage.setItem("schemes-lang", locale);
  act(() => {
    window.dispatchEvent(
      new StorageEvent("storage", { key: "schemes-lang", newValue: locale }),
    );
  });
}

function renderPage() {
  return render(
    <LanguageProvider>
      <WhatsNewPageContent />
    </LanguageProvider>,
  );
}

describe("WhatsNewPageContent", () => {
  it("lists new schemes and app updates, then marks them seen", async () => {
    serve(data);

    renderPage();

    const scheme = await screen.findByRole("link", {
      name: /Eldercare Respite Grant/,
    });
    expect(scheme).toHaveAttribute("href", "/schemes/abc");
    const updates = screen.getByRole("region", { name: "Site updates" });
    expect(
      within(updates).getByRole("heading", {
        name: "Ask in your own language",
      }),
    ).toBeInTheDocument();
    expect(within(updates).getByText("New")).toBeInTheDocument();
    expect(
      within(updates).getByRole("link", {
        name: "#465 (change on GitHub, opens in new tab)",
      }),
    ).toHaveAttribute(
      "href",
      "https://github.com/bettersg/SchemesSG_v3/pull/465",
    );
    // An update dated after the visit still counts as seen once the page showed it.
    expect(readWhatsNewSeen()).toBe(Date.parse("2099-01-02T00:00:00Z"));
  });

  it("marks an untranslated entry as English", async () => {
    serve(data);
    renderPage();
    switchTo("ms");

    await screen.findByRole("heading", { name: "Kemas kini laman" });
    expect(
      screen.getByRole("heading", { name: "Ask in your own language" }),
    ).toHaveAttribute("lang", "en");

    // The language store outlives the render, so put English back for later tests.
    switchTo("en");
  });

  it("explains empty sections instead of leaving them blank", async () => {
    serve({ updates: [], new_schemes: [] });

    renderPage();

    expect(
      await screen.findByText(/No new schemes in the last two months/),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Browse every scheme" }),
    ).toHaveAttribute("href", "/catalog");
    expect(screen.getByText("No updates to show yet.")).toBeInTheDocument();
  });

  it("opens the latest week and summarises older weeks until asked", async () => {
    const dec1 = "2026-12-01T08:40:25+00:00";
    const nov16 = "2026-11-16T09:06:00+00:00";
    serve({
      updates: [],
      schemes_updated_at: dec1,
      new_schemes: [
        {
          scheme_id: "a",
          scheme: "Rent Relief",
          scheme_type: ["Financial Assistance"],
          created_at: "2026-11-28T00:00:00Z",
          added_on: dec1,
        },
        {
          scheme_id: "b",
          scheme: "Mystery Fund",
          scheme_type: ["Unknown type"],
          created_at: "2026-11-27T00:00:00Z",
          added_on: dec1,
        },
        {
          scheme_id: "c",
          scheme: "Bill Help",
          scheme_type: ["Financial Assistance"],
          created_at: "2026-11-27T00:00:00Z",
          added_on: dec1,
        },
        {
          scheme_id: "d",
          scheme: "Eldercare Grant",
          scheme_type: ["Seniors & Caregiving"],
          created_at: "2026-11-10T00:00:00Z",
          added_on: nov16,
        },
      ],
    });

    renderPage();
    const section = await screen.findByRole("region", { name: "New schemes" });
    expect(
      within(section).getByText("Last updated 1 Dec 2026"),
    ).toBeInTheDocument();

    const runs = within(section)
      .getAllByRole("listitem")
      .filter((li) => li.querySelector(":scope > time"));
    expect(runs.map((li) => li.querySelector("time")!.textContent)).toEqual([
      "1 Dec 2026",
      "16 Nov 2026",
    ]);
    expect(
      within(runs[0]).getByRole("heading", { level: 3 }),
    ).toHaveTextContent("3 new schemes");
    expect(
      within(runs[0])
        .getAllByRole("link")
        .map((l) => l.textContent),
    ).toEqual(["Rent Relief", "Bill Help", "Mystery Fund"]);

    // The older week shows counts by category until opened.
    expect(within(runs[1]).queryByRole("link")).toBeNull();
    expect(
      within(runs[1]).getByText("Seniors & Caregiving"),
    ).toBeInTheDocument();
    const show = within(runs[1]).getByRole("button", { name: "Show 1 scheme" });
    await userEvent.click(show);
    expect(
      within(runs[1]).getByRole("link", { name: "Eldercare Grant" }),
    ).toHaveAttribute("href", "/schemes/d");
    expect(show).toHaveAccessibleName("Hide schemes");
    expect(show).toHaveAttribute("aria-expanded", "true");
  });

  it("keeps weeks beyond the latest four behind Show earlier updates", async () => {
    const weeks = Array.from({ length: 5 }, (_, i) =>
      new Date(Date.UTC(2026, 10, 28) - i * 7 * 86_400_000).toISOString(),
    );
    serve({
      updates: [],
      new_schemes: weeks.map((added_on, i) => ({
        scheme_id: `s${i}`,
        scheme: `Scheme ${i}`,
        created_at: added_on,
        added_on,
      })),
    });

    renderPage();
    const section = await screen.findByRole("region", { name: "New schemes" });
    const countRuns = () =>
      within(section).getAllByRole("heading", { level: 3 }).length;
    await within(section).findByRole("button", {
      name: "Show earlier updates",
    });
    expect(countRuns()).toBe(4);

    await userEvent.click(
      within(section).getByRole("button", { name: "Show earlier updates" }),
    );

    expect(countRuns()).toBe(5);
  });

  it("shows the latest three releases and expands to earlier ones", async () => {
    const releases = Array.from({ length: 4 }, (_, i) => ({
      tag: `v1.${i}.0`,
      published_at: `2026-11-0${4 - i}T00:00:00Z`,
      entries: [
        { ...data.updates[0].entries[0], title: { en: `Change ${i}` } },
      ],
    }));
    serve({ updates: releases, new_schemes: [] });

    renderPage();
    const toggle = await screen.findByRole("button", {
      name: "Show earlier updates",
    });
    const updates = screen.getByRole("region", { name: "Site updates" });
    expect(within(updates).getAllByRole("heading", { level: 3 })).toHaveLength(
      3,
    );

    await userEvent.click(toggle);

    expect(within(updates).getAllByRole("heading", { level: 3 })).toHaveLength(
      4,
    );
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });

  it("offers a retry when the updates fail to load", async () => {
    const calls = serve(500, data);

    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Try again" }),
    );

    expect(
      await screen.findByRole("link", { name: /Eldercare Respite Grant/ }),
    ).toBeInTheDocument();
    expect(calls()).toBe(2);
    expect(readWhatsNewSeen()).not.toBeNull();
  });
});
