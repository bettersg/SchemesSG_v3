import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { activateLocale } from "@/i18n/lingui";
import { I18nWrapper } from "@/test/i18n-wrapper";
import { FollowUpSuggestions } from "./follow-up-suggestions";

afterEach(() => act(() => activateLocale("en")));

it.each([
  ["en", "Ask in this chat:"],
  ["zh", "在此对话中提问："],
  ["ms", "Tanya dalam sembang ini:"],
  ["ta", "இந்த உரையாடலில் கேட்கவும்:"],
] as const)("says that suggestions continue the chat, in sight and to screen readers (%s)", async (locale, label) => {
  await activateLocale(locale);
  const onSelect = vi.fn();
  render(
    <I18nWrapper>
      <FollowUpSuggestions suggestions={[{ label: "Check eligibility", value: "Check whether I qualify" }]} onSelect={onSelect} />
    </I18nWrapper>,
  );

  expect(screen.getByText(label)).toBeVisible();
  await userEvent.click(within(screen.getByRole("group", { name: label })).getByRole("button", { name: /^Check eligibility/ }));
  expect(onSelect).toHaveBeenCalledWith("Check whether I qualify");
});
