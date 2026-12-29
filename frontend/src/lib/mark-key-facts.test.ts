import { describe, expect, it } from "vitest";
import { markKeyFacts } from "./mark-key-facts";

/** Text in, text out with each highlight in brackets. */
function marked(text: string, tagName = "p") {
  const tree = { type: "root", children: [{ type: "element", tagName, children: [{ type: "text", value: text }] }] };
  markKeyFacts()(tree);
  return (tree.children[0].children as { value?: string; children?: { value: string }[] }[])
    .map((node) => node.value ?? `[${node.children![0].value}]`)
    .join("");
}

describe("markKeyFacts", () => {
  it.each([
    ["Up to $8,500, then $1.5 million.", "Up to [$8,500], then [$1.5 million]."],
    ["Income of $3,600 and below", "Income of [$3,600] and below"],
    ["Covers 80% of fees", "Covers [80%] of fees"],
    ["For seniors aged 65 and above", "For seniors [aged 65 and above]"],
    ["Academy (Age 13–17)", "Academy ([Age 13–17])"],
    ["Children 7 to 12 years old", "Children [7 to 12 years old]"],
    ["You must be at least 21 years old", "You must be [at least 21 years old]"],
    ["Sent within 2-4 weeks", "Sent within [2-4 weeks]"],
    ["Processed in 15 working days", "Processed in [15 working days]"],
    ["Children aged 18 months to 6 years", "Children [aged 18 months to 6 years]"],
    ["For children aged 1.5 to 6 years", "For children [aged 1.5 to 6 years]"],
    ["Babies aged 2 to 18 months", "Babies [aged 2 to 18 months]"],
    ["Pays S$500 a month", "Pays [S$500] a month"],
  ])("highlights %j", (text, expected) => {
    expect(marked(text)).toBe(expected);
  });

  it.each(["at least 1 of 6 Activities of Daily Living", "Singapore 159053", "Call 6506 2187", "since 1965", "Block 12, #01-01", "over 20 centres", "24 hours a day", "the oldest member is aged 100"])(
    "leaves %j alone",
    (text) => {
      expect(marked(text)).toBe(text);
    },
  );

  it("does not touch the text of a link", () => {
    expect(marked("Pay $50", "a")).toBe("Pay $50");
  });
});
