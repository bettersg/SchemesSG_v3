import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { makeScheme } from "@/test/fixtures/scheme";
import type { SchemeTag } from "@/lib/scheme-relations";
import SchemeDetail from "./scheme-detail";
import { AppProviders } from "@/providers";
import { LanguageProvider, useLanguage } from "@/lib/landing-i18n";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", async (importOriginal) => ({
  ...(await importOriginal<typeof import("next/navigation")>()),
  useRouter: () => ({ push }),
}));

const track = vi.hoisted(() => vi.fn());
vi.mock("@/lib/analytics", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/analytics")>()),
  track,
}));

const originalClipboard = Object.getOwnPropertyDescriptor(
  navigator,
  "clipboard",
);

beforeEach(() => {
  track.mockReset();
  push.mockReset();
  sessionStorage.clear();
});

afterEach(() => {
  if (originalClipboard) {
    Object.defineProperty(navigator, "clipboard", originalClipboard);
  } else {
    Reflect.deleteProperty(navigator, "clipboard");
  }
  window.history.replaceState(null, "", "/");
});

const NO_LOOK = { hues: [], onDark: false };

const kidneyFund = makeScheme({
  schemeId: "kidney-fund",
  schemeName: "Kidney Live Donor Support Fund",
  agency: "National Kidney Foundation",
  summary: "Helps live kidney donors with screening, lost income and insurance.",
  description: "Support includes:\n\n• Cash assistance\n\n• Case guidance\n\nApply when ready.",
  schemeType: ["General Healthcare Subsidies"],
  targetAudience: ["Low income", "Families"],
  benefits: ["Financial assistance for healthcare", "Casework"],
  eligibilityText: "Singapore Citizens or Permanent Residents.",
  howToApply: "1. Get a referral form.\n2. Send it to the agency.",
  serviceArea: "Singapore",
  contact: [
    {
      planningArea: "NOVENA",
      phones: ["6506 2187"],
      emails: ["apply@nkf.example"],
      address: "81 Kim Keat Road",
    },
  ],
  link: "https://nkf.example/fund",
});

const similar = [
  { schemeId: "dialysis", schemeName: "Peritoneal Dialysis", agency: "Kidney Dialysis Foundation", image: "", summary: "Dialysis at home.", look: NO_LOOK },
  { schemeId: "cancer", schemeName: "Cancer Care Fund", agency: "Singapore Cancer Society", image: "", summary: "", look: { hues: [25], onDark: false } },
];

const tags: SchemeTag[] = [
  { kind: "category", value: "Health & Wellbeing", href: "/catalog/health-wellbeing", count: 241 },
  { kind: "audience", value: "Low income", href: "/catalog?audience=Low+income", count: 109 },
];

function page(props: Partial<ComponentProps<typeof SchemeDetail>> = {}) {
  return (
    <LanguageProvider>
      <AppProviders>
        <SchemeDetail scheme={kidneyFund} look={NO_LOOK} similar={similar} tags={tags} {...props} />
      </AppProviders>
    </LanguageProvider>
  );
}

const factNamed = (name: string) =>
  screen.getByRole("heading", { name }).closest("section")!;

describe("SchemeDetail", () => {
  it("opens with the name, the agency, then the whole summary, all marked as English", () => {
    const { container } = render(page());

    const name = screen.getByRole("heading", { level: 1, name: kidneyFund.schemeName });
    const summary = screen.getByText(kidneyFund.summary);
    const agency = within(container.querySelector("header")!).getByText(kidneyFund.agency);
    expect(name.compareDocumentPosition(agency)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(agency.compareDocumentPosition(summary)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    for (const text of [name, agency, summary]) {
      expect(text.closest("[lang]")).toHaveAttribute("lang", "en");
    }
  });

  it("puts the details straight after the summary, before every other fact", () => {
    render(page());

    const summary = screen.getByText(kidneyFund.summary);
    const details = factNamed("Details");
    expect(summary.nextElementSibling).toBe(details);
    for (const later of ["Who it’s for", "Type of help", "Who can apply", "How to apply", "Phone"]) {
      expect(details.compareDocumentPosition(factNamed(later))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    }
  });

  it("answers who it is for and the type of help in plain text, once", () => {
    render(page());

    expect(factNamed("Who it’s for")).toHaveTextContent("Low income, families");
    expect(factNamed("Type of help")).toHaveTextContent("Financial assistance for healthcare, casework");
    expect(screen.getAllByText(/financial assistance for healthcare/i)).toHaveLength(1);
  });

  it("keeps the numbers of numbered steps and turns typed bullets into a list", () => {
    render(page());

    const steps = within(factNamed("How to apply")).getByRole("list");
    expect(steps.tagName).toBe("OL");
    expect(within(steps).getAllByRole("listitem")).toHaveLength(2);
    expect(within(factNamed("Details")).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Cash assistance", "Case guidance"]);
  });

  it("reads every way a record marks a bullet, and keeps sub-points under their point", () => {
    render(page({ scheme: { ...kidneyFund, description: "Covers:\n•Taxi fares\n  • To school\n  • To work\n– Wheelchair hire" } }));

    const [outer] = within(factNamed("Details")).getAllByRole("list");
    expect([...outer.children].map((item) => item.firstChild?.textContent?.trim())).toEqual(["Taxi fares", "Wheelchair hire"]);
    expect(within(outer).getByRole("list").textContent?.replace(/\s+/g, " ").trim()).toBe("To school To work");
  });

  it("links every contact and reports calls and emails", () => {
    render(page());

    const phone = screen.getByRole("link", { name: "6506 2187" });
    expect(phone).toHaveAttribute("href", "tel:65062187");
    fireEvent.click(phone);
    expect(track).toHaveBeenCalledWith("agency_contact_click", { contact_method: "phone" });
    expect(screen.getByRole("link", { name: "apply@nkf.example" })).toHaveAttribute("href", "mailto:apply@nkf.example");
    expect(screen.getByRole("link", { name: /81 Kim Keat Road/ })).toHaveAttribute("href", expect.stringContaining("google.com/maps"));
  });

  it("makes contacts typed in the text tappable, and reports them like the listed ones", () => {
    render(page({ scheme: { ...kidneyFund, howToApply: "Email help@nkf.example, call 6555 1234 or see www.nkf.example/apply." } }));

    const text = within(factNamed("How to apply"));
    const email = text.getByRole("link", { name: "help@nkf.example" });
    expect(email).toHaveAttribute("href", "mailto:help@nkf.example");
    fireEvent.click(email);
    expect(track).toHaveBeenCalledWith("agency_contact_click", { contact_method: "email" });
    expect(text.getByRole("link", { name: "6555 1234" })).toHaveAttribute("href", "tel:65551234");
    const site = text.getByRole("link", { name: /^www\.nkf\.example\/apply ?\(opens in a new tab\)$/ });
    expect(site).toHaveAttribute("href", "https://www.nkf.example/apply");
    expect(site).toHaveAttribute("rel", expect.stringContaining("noopener"));
  });

  it("says where Visit website leads and when the record last changed", () => {
    // Midnight in Singapore is still the previous month in UTC.
    render(page({ scheme: { ...kidneyFund, lastUpdated: "2025-09-30T17:00:00.000Z" } }));

    expect(screen.getAllByRole("link", { name: /^Visit website nkf\.example \(opens in a new tab\)$/ })[0]).toHaveAttribute("href", kidneyFund.link);
    expect(factNamed("Last updated")).toHaveTextContent("October 2025");
  });

  it("lists a branch once when the record repeats it", () => {
    const [branch] = kidneyFund.contact;
    render(page({ scheme: { ...kidneyFund, contact: [branch, { ...branch }] } }));

    expect(screen.getAllByRole("link", { name: "6506 2187" })).toHaveLength(1);
  });

  it("keeps each branch's contacts together when there are several", () => {
    render(
      page({
        scheme: {
          ...kidneyFund,
          contact: [
            { planningArea: "BEDOK", phones: ["6111 1111"] },
            { planningArea: "TOA PAYOH", phones: ["6222 2222"] },
          ],
        },
      }),
    );

    expect(within(factNamed("Bedok")).getByRole("link")).toHaveTextContent("6111 1111");
    expect(within(factNamed("Toa Payoh")).getByRole("link")).toHaveTextContent("6222 2222");
  });

  it("lists every branch even when the scheme has no eligibility or steps", () => {
    const areas = ["BEDOK", "TOA PAYOH", "YISHUN"];
    render(
      page({
        scheme: makeScheme({
          schemeId: "branches",
          schemeName: "Branches",
          agency: "TOUCH",
          description: "Centres across the island.",
          contact: areas.map((planningArea, index) => ({ planningArea, phones: [`6111 000${index}`] })),
        }),
      }),
    );

    expect(within(factNamed("Bedok")).getByRole("link")).toHaveTextContent("6111 0000");
    expect(within(factNamed("Yishun")).getByRole("link")).toHaveTextContent("6111 0002");
    expect(factNamed("Not listed yet")).toHaveTextContent("Check the agency’s website for who can apply and how to apply.");
  });

  it("names what is not listed and points to the agency, without empty rows", () => {
    render(
      page({
        scheme: makeScheme({ schemeId: "sparse", schemeName: "Sparse", agency: "TOUCH", description: "Advocacy for caregivers.", howToApply: "Call us.", link: "https://touch.example" }),
      }),
    );

    expect(factNamed("Not listed yet")).toHaveTextContent("Check the agency’s website for who can apply and contact details.");
    expect(screen.queryByRole("heading", { name: "Who it’s for" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "How to apply" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Type of help" })).not.toBeInTheDocument();
  });

  it("shares the page address", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    window.history.replaceState(null, "", "/schemes/kidney-fund");
    render(page());

    fireEvent.click(screen.getAllByRole("button", { name: "Share scheme" })[0]);

    await waitFor(() => expect(writeText).toHaveBeenCalledWith(window.location.href));
    expect(await screen.findByRole("button", { name: "Link copied" })).toBeVisible();
    expect(screen.getByText("Link copied")).toBeVisible();
    expect(track).toHaveBeenCalledWith("scheme_shared", { share_outcome: "clipboard" });
  });

  it("offers tags with the size of the list each opens", () => {
    render(page());

    expect(screen.getByRole("link", { name: "Health & Wellbeing, 241 schemes" })).toHaveAttribute("href", "/catalog/health-wellbeing");
    expect(screen.getByRole("link", { name: "Low income, 109 schemes" })).toHaveAttribute("href", "/catalog?audience=Low+income");
    expect(screen.getByRole("link", { name: "Similar" })).toHaveAttribute("href", "#similar");
    expect(screen.getByRole("link", { name: "How to apply" })).toHaveAttribute("href", `#${factNamed("How to apply").id}`);
  });

  it("draws and, or and slashes in tags as symbols, and still reads out the words", () => {
    const audience = (value: string): SchemeTag => ({ kind: "audience", value, href: `/catalog?audience=${value}`, count: 9 });
    render(page({ tags: [audience("Persons with chronic or terminal illnesses"), audience("Malay/Muslim community"), { ...audience("Care and Share"), kind: "agency" }] }));
    /** What people see: the text without the parts kept for screen readers. */
    const seen = (name: string) => {
      const tag = screen.getByRole("link", { name }).cloneNode(true) as HTMLElement;
      const symbols = tag.querySelectorAll("svg").length;
      tag.querySelectorAll(".sr-only").forEach((hidden) => hidden.remove());
      return [tag.textContent, symbols];
    };

    expect(seen("Persons with chronic or terminal illnesses, 9 schemes")).toEqual(["Persons with chronic  terminal illnesses9", 1]);
    expect(seen("Malay/Muslim community, 9 schemes")).toEqual(["MalayMuslim community9", 1]);
    expect(seen("Care and Share, 9 schemes")).toEqual(["Care and Share9", 0]);
  });

  it("links to similar schemes and reports which one was opened", () => {
    render(page());

    const list = within(screen.getByRole("region", { name: "Similar schemes" })).getAllByRole("listitem");
    expect(list).toHaveLength(2);
    const second = within(list[1]).getByRole("link", { name: /Cancer Care Fund/ });
    expect(second).toHaveAttribute("href", "/schemes/cancer");
    expect(second).toHaveTextContent("Singapore Cancer Society");
    fireEvent.click(second);
    expect(track).toHaveBeenCalledWith("select_item", {
      item_list_id: "similar_schemes",
      items: [{ item_id: "cancer", item_name: "Cancer Care Fund", index: 1 }],
    });
  });

  it("drops the similar section and its tag when nothing matches, and still offers search", () => {
    render(page({ similar: [] }));

    expect(screen.queryByText("Similar schemes")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Similar" })).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Describe your situation" })).toBeVisible();
  });

  it("searches with what the visitor typed, after anything already in their chat", async () => {
    const earlier = [{ type: "user", text: "help with rent" }, { type: "bot", text: "Here are some schemes." }];
    sessionStorage.setItem("userMessages", JSON.stringify(earlier));
    render(page());
    const box = screen.getByRole("textbox", { name: "Describe your situation" });

    fireEvent.keyDown(box, { key: "Enter" });
    expect(push).not.toHaveBeenCalled();

    fireEvent.change(box, { target: { value: "  I am 70 and need a taxi to dialysis " } });
    fireEvent.keyDown(box, { key: "Enter", isComposing: true });
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
    expect(push).not.toHaveBeenCalled();

    // A double click sends it once.
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(push).toHaveBeenCalledExactlyOnceWith("/");
    expect(track).toHaveBeenCalledWith("select_content", { content_type: "scheme_search_entry", item_id: "kidney-fund" });
    await waitFor(() =>
      expect(JSON.parse(sessionStorage.getItem("userMessages")!)).toEqual([...earlier, { type: "user", text: "I am 70 and need a taxi to dialysis", scheme: { id: "kidney-fund", name: kidneyFund.schemeName } }]),
    );
  });

  it("turns a link that is only a number into a source, and leaves other links and phone numbers alone", () => {
    render(
      page({
        scheme: {
          ...kidneyFund,
          eligibilityText: 'Donors aged 21 and above [1](https://nkf.test/fund "Donor fund (2026)") [2](https://moh.test/rules)',
          howToApply: "Fill in the [form](https://nkf.test/form) or call 65062187",
        },
      }),
    );

    expect(screen.getByRole("button", { name: "Source 1: Donor fund (2026)" })).toHaveTextContent("1");
    expect(screen.getByRole("button", { name: "Source 2: moh.test" })).toBeVisible();
    expect(screen.getByRole("link", { name: /^form/ })).toHaveAttribute("href", "https://nkf.test/form");
    expect(screen.getByRole("link", { name: "65062187" })).toHaveAttribute("href", "tel:65062187");
  });

  it("says which area a scheme's one address is in", () => {
    render(page());

    expect(factNamed("Location")).toHaveTextContent("Novena");
  });

  it("reports one view per scheme, however often the page renders", () => {
    const { rerender } = render(page());
    rerender(page());
    rerender(page({ scheme: { ...kidneyFund } }));
    const views = () => track.mock.calls.filter(([event]) => event === "view_item");
    expect(views()).toEqual([
      ["view_item", { items: [{ item_id: "kidney-fund", item_name: kidneyFund.schemeName, item_category: "General Healthcare Subsidies" }] }],
    ]);

    rerender(page({ scheme: { ...kidneyFund, schemeId: "next" } }));
    expect(views()).toHaveLength(2);
  });

  it("warns when the scheme's official website failed our last check", () => {
    render(page({ scheme: { ...kidneyFund, status: "inactive" } }));

    expect(screen.getByRole("heading", { name: "We couldn't reach this scheme's website", level: 2 })).toBeVisible();
    expect(screen.getByText(/details below may be out of date/i)).toBeVisible();
    // The agency's contact details stay, so people can still confirm with them.
    expect(screen.getByText("6506 2187")).toBeVisible();
  });

  it.each([
    ["under who can apply", {}, "Who can apply"],
    ["under how to apply when who can apply is not listed", { eligibilityText: "" }, "How to apply"],
  ])("says once that details can change, %s", (_, missing, section) => {
    render(page({ scheme: { ...kidneyFund, ...missing } }));

    const reminder = within(factNamed(section)).getByText(/Details can change/);
    expect(screen.getAllByText(/can change/)).toEqual([reminder]);
    expect(factNamed(section).lastElementChild).toBe(reminder);
    const link = within(reminder).getByRole("link", { name: /^official website ?\(opens in a new tab\)$/ });
    expect(link).toHaveAttribute("href", kidneyFund.link);
    expect(link).toHaveAttribute("target", "_blank");
  });

  it("says that details can change even when a scheme lists neither, or has no website", () => {
    render(page({ scheme: { ...kidneyFund, eligibilityText: "", howToApply: "", link: "" } }));

    const reminder = screen.getByText(/Details can change/);
    expect(reminder).toHaveTextContent("Details can change. Check the official website for the latest.");
    expect(within(reminder).queryByRole("link")).not.toBeInTheDocument();
    expect(factNamed("Type of help").parentElement!.lastElementChild).toBe(reminder);
  });

  it("opens the official website in a new tab however its address is typed", () => {
    render(page({ scheme: { ...kidneyFund, link: " Https://nkf.example/fund" } }));

    expect(screen.getByRole("link", { name: /^official website/ })).toHaveAttribute("target", "_blank");
  });

  it("does not send people to a website that failed our last check", () => {
    render(page({ scheme: { ...kidneyFund, status: "inactive" } }));

    expect(screen.queryByText(/Details can change/)).not.toBeInTheDocument();
  });

  it("does not explain the language on an English page", () => {
    render(page());

    expect(screen.queryByText(/details are in English/)).not.toBeInTheDocument();
  });

  it("shows no website warning for a listed scheme", () => {
    render(page({ scheme: { ...kidneyFund, status: "active" } }));

    expect(screen.queryByText("We couldn't reach this scheme's website")).not.toBeInTheDocument();
  });

  it("translates its labels and tags, and leaves the scheme's own text in English", async () => {
    function LocaleButtons() {
      const { setLocale } = useLanguage();
      return (
        <>
          <button onClick={() => setLocale("zh")}>zh</button>
          <button onClick={() => setLocale("en")}>en</button>
        </>
      );
    }
    render(
      <LanguageProvider>
        <AppProviders>
          <LocaleButtons />
          <SchemeDetail
            scheme={{ ...kidneyFund, benefits: [...kidneyFund.benefits, "Animal welfare services"] }}
            look={NO_LOOK}
            similar={similar}
            tags={tags}
          />
        </AppProviders>
      </LanguageProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "zh" }));
    try {
      // The Chinese catalog loads asynchronously, slower under coverage.
      expect(await screen.findByRole("heading", { name: "如何申请" }, { timeout: 5000 })).toBeVisible();
      expect(screen.getByRole("heading", { name: kidneyFund.schemeName })).toBeVisible();
      expect(screen.getAllByRole("link", { name: /^健康/ }).length).toBeGreaterThan(0);
      expect(screen.getByText(/大多只有英文/)).toBeVisible();
      // The link keeps the English word, which the catalogue filters by.
      for (const tag of screen.getAllByRole("link", { name: /^低收入人士/ })) {
        expect(tag).toHaveAttribute("href", "/catalog?audience=Low+income");
      }
      expect(screen.getByText("家庭")).not.toHaveAttribute("lang");
      expect(screen.getByText("社工个案跟进")).not.toHaveAttribute("lang");
      // Not on the list, so it stays English and is read out as English.
      expect(screen.getByText("animal welfare services")).toHaveAttribute("lang", "en");
      expect(screen.getByRole("link", { name: /^官方网站/ })).toHaveAttribute("href", kidneyFund.link);
      expect(screen.getByRole("link", { name: /对话/ })).toHaveAttribute("href", "/#search=Kidney+Live+Donor+Support+Fund");
    } finally {
      // The saved locale is module state; leave English for other tests.
      fireEvent.click(screen.getByRole("button", { name: "en" }));
    }
  });
});
