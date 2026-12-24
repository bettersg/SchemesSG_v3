import { readFileSync } from "node:fs";
import { parsePoFile } from "@lingui/format-po";
import { expect, it } from "vitest";
import linguiConfig from "../../lingui.config";

it.each(linguiConfig.locales)(
  "%s keeps the translated scroll-to-top label and its translator note",
  (locale) => {
    const source = readFileSync(
      `src/locales/${locale}/messages.po`,
      "utf8",
    );
    const catalog = parsePoFile(source);
    const label = catalog.items.find(
      (item) => item.msgid === "Scroll to top" && !item.obsolete,
    );

    expect(label?.msgstr[0]?.trim()).toBeTruthy();
    expect(label?.extractedComments.some((comment) => comment.trim())).toBe(true);
    expect(label?.flags.fuzzy).toBeFalsy();
  },
);
