import { readFileSync } from "node:fs";
import path from "node:path";
import { afterAll, describe, expect, it } from "vitest";
import { activateLocale, i18n } from "@/i18n/lingui";
import { termLabel } from "./term-labels";

// The list the backend tags schemes from.
const list: Record<string, { name: string }[]> = JSON.parse(
  readFileSync(
    path.resolve("../backend/functions/new_scheme/taxonomy_data.json"),
    "utf8",
  ),
);
const terms = ["who_is_it_for", "what_it_gives", "scheme_type"].flatMap(
  (field) => list[field].map(({ name }) => name),
);

describe("termLabel", () => {
  afterAll(() => activateLocale("en"));

  it.each(["zh", "ms", "ta"] as const)(
    "has a translation in %s for every word on the backend's list",
    async (locale) => {
      await activateLocale(locale);
      const untranslated = terms.filter((term) => termLabel(i18n, term).lang);
      expect(untranslated).toEqual([]);
    },
  );

  it("shows a word that is not on the list in English, marked as English", async () => {
    await activateLocale("zh");
    expect(termLabel(i18n, "Animal welfare services")).toEqual({
      text: "Animal welfare services",
      lang: "en",
    });
  });

  it("finds a word whatever its capitals, and keeps them in English", async () => {
    await activateLocale("zh");
    expect(termLabel(i18n, "Low Income")).toEqual({ text: "低收入人士" });
    await activateLocale("en");
    expect(termLabel(i18n, "Low Income")).toEqual({ text: "Low Income", lang: "en" });
  });
});
