import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SchemeCard from "./scheme-card";
import { makeScheme } from "@/test/fixtures/scheme";
import { I18nWrapper } from "@/test/i18n-wrapper";
import { activateLocale } from "@/i18n/lingui";

const trackMock = vi.hoisted(() => vi.fn());

vi.mock("@/lib/analytics", () => ({
  track: trackMock,
}));

describe("SchemeCard analytics", () => {
  beforeEach(() => trackMock.mockReset());

  it("sends select_item with index inside items array when clicked with list prop", async () => {
    const user = userEvent.setup();
    const scheme = makeScheme({
      schemeId: "test-scheme",
      schemeName: "Test Scheme",
      agency: "Test Agency",
      schemeType: ["Financial Assistance"],
    });

    render(
      <I18nWrapper>
        <SchemeCard scheme={scheme} list={{ id: "catalog", index: 5 }} />
      </I18nWrapper>,
    );

    const link = screen.getByRole("link", {
      name: /Test Scheme, Test Agency/,
    });

    await user.click(link);

    expect(trackMock).toHaveBeenCalledTimes(1);
    expect(trackMock).toHaveBeenCalledWith("select_item", {
      item_list_id: "catalog",
      items: [
        {
          item_id: "test-scheme",
          item_name: "Test Scheme",
          item_category: "Financial Assistance",
          index: 5,
        },
      ],
    });
  });

  it("sends the English category from a card shown in Chinese", async () => {
    await activateLocale("zh");
    try {
      render(
        <I18nWrapper>
          <SchemeCard
            scheme={makeScheme({ schemeType: ["Mental Health"] })}
            list={{ id: "catalog", index: 0 }}
          />
        </I18nWrapper>,
      );

      await userEvent.click(screen.getByText("心理健康"));

      expect(trackMock).toHaveBeenCalledWith(
        "select_item",
        expect.objectContaining({
          items: [expect.objectContaining({ item_category: "Mental Health" })],
        }),
      );
    } finally {
      await activateLocale("en");
    }
  });

  it("does not send analytics when clicked without list prop", async () => {
    const user = userEvent.setup();
    const scheme = makeScheme({
      schemeId: "test-scheme",
      schemeName: "Test Scheme",
      agency: "Test Agency",
    });

    render(
      <I18nWrapper>
        <SchemeCard scheme={scheme} />
      </I18nWrapper>,
    );

    const link = screen.getByRole("link", {
      name: /Test Scheme, Test Agency/,
    });

    await user.click(link);

    expect(trackMock).not.toHaveBeenCalled();
  });
});

describe("SchemeCard text", () => {
  it("leaves source numbers out when it shows the description", () => {
    const scheme = makeScheme({
      summary: "",
      description: 'Visits are on Saturdays. [1](https://a.sg/visits "Visits (2026)") Join us.',
    });

    render(
      <I18nWrapper>
        <SchemeCard scheme={scheme} />
      </I18nWrapper>,
    );

    expect(screen.getByText("Visits are on Saturdays. Join us.")).toBeInTheDocument();
  });
});
