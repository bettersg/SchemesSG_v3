import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import Markdown from "react-markdown";
import { describe, expect, it } from "vitest";
import { isCitation, keepCitationsTogether, withoutCitations } from "./citations";
import { linkContacts } from "./link-contacts";

const A = '[2](https://a.sg/x "Form (2026), page 1")';
const B = "[3](https://b.sg/y)";

/** The page's Markdown, with each unbreakable group in braces and each link as its text in brackets. */
const grouped = (text: string) =>
  renderToStaticMarkup(createElement(Markdown, { rehypePlugins: [keepCitationsTogether] }, text))
    .replace(/<span class="whitespace-nowrap">(.*?)<\/span>/g, "{$1}")
    .replace(/<a [^>]*>(.*?)<\/a>/g, "[$1]")
    .replace(/<\/?p>/g, "");

describe("isCitation", () => {
  it("is a web link whose text is only digits", () => {
    expect(isCitation("2", "https://a.sg")).toBe(true);
    // A phone number typed without spaces is digits too, once it is linked.
    expect(isCitation("68174202", "tel:68174202")).toBe(false);
    expect(isCitation("2", "javascript:alert(1)")).toBe(false);
    expect(isCitation("Form 2", "https://a.sg")).toBe(false);
  });
});

describe("keepCitationsTogether", () => {
  it.each([
    ["the last word and every number", `a parent's consent ${A} ${B}`, "a parent&#x27;s {consent [2] [3]}"],
    ["numbers typed without a space", `consent${A}${B} or not`, "{consent [2] [3]} or not"],
    ["the full stop after a number", `takes 15 minutes ${A}. Then wait`, "takes 15 {minutes [2].} Then wait"],
    ["short bold text", `within **3 working days** ${A}`, "within {<strong>3 working days</strong> [2]}"],
    ["only the end of long bold text", `for **Singapore Citizens and Permanent Residents** ${A}`, "for <strong>Singapore Citizens and Permanent </strong>{<strong>Residents</strong> [2]}"],
    ["numbers alone after a word too long for a phone", `see ${"x".repeat(40)} ${A} ${B}`, `see ${"x".repeat(40)} {[2] [3]}`],
  ])("ties %s", (_, text, expected) => {
    expect(grouped(text)).toBe(expected);
  });

  it("leaves text without citations alone", () => {
    expect(grouped("Ask [Safe Place](https://a.sg) first.")).toBe("Ask [Safe Place] first.");
  });
});

describe("withoutCitations", () => {
  it("leaves the text as it reads, whatever brackets the title or address holds", () => {
    expect(withoutCitations(`consent ${A} ${B}. Ask`)).toBe("consent. Ask");
    expect(withoutCitations('Rules [1](https://a.sg/Form_(2026).pdf "Say \\"hi\\" (now)")')).toBe("Rules");
    expect(withoutCitations("[Apply](https://a.sg/apply) by [post](https://b.sg)")).toBe("[Apply](https://a.sg/apply) by [post](https://b.sg)");
  });
});

describe("linkContacts beside a citation", () => {
  it("does not link a number or address inside a title", () => {
    const text = 'consent [2](https://a.sg/x "Form (2026), call 6817 4202 or see www.b.sg")';
    const html = (remarkPlugins: (typeof linkContacts)[]) => renderToStaticMarkup(createElement(Markdown, { remarkPlugins }, text));
    expect(html([linkContacts])).toBe(html([]));
  });
});
