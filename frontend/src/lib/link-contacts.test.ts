import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import Markdown from "react-markdown";
import { describe, expect, it } from "vitest";
import { keepPhoneLinks, linkContacts } from "./link-contacts";

/** The text as people see it, with each link written as [text](address) and bold as **text**. */
const shown = (text: string) =>
  renderToStaticMarkup(createElement(Markdown, { remarkPlugins: [linkContacts], urlTransform: keepPhoneLinks }, text))
    .replace(/<a href="(.*?)">(.*?)<\/a>/g, "[$2]($1)")
    .replace(/<\/?strong>/g, "**")
    .replace(/<\/?p>/g, "");

describe("linkContacts", () => {
  it("links the emails, phone numbers and web addresses typed in text", () => {
    expect(shown("Email tss@sgenable.sg.")).toBe("Email [tss@sgenable.sg](mailto:tss@sgenable.sg).");
    expect(shown("Call 6448 6658 or 1800 2744 788.")).toBe("Call [6448 6658](tel:64486658) or [1800 2744 788](tel:18002744788).");
    expect(shown("+65 6305 9620")).toBe("[+65 6305 9620](tel:+6563059620)");
    expect(shown("Call 6797-6797")).toBe("Call [6797-6797](tel:67976797)");
    expect(shown("visit www.tinklefriend.sg. For more")).toBe("visit [www.tinklefriend.sg](https://www.tinklefriend.sg). For more");
    expect(shown("(https://example.sg/apply?id=1)")).toBe("([https://example.sg/apply?id=1](https://example.sg/apply?id=1))");
  });

  it("ends a web address before the text or table border that follows it without a space", () => {
    const link = "[https://a.sg/apply?id=1](https://a.sg/apply?id=1)";
    for (const after of ["，查询电话请看官网。", "。", "申请", "இல் விண்ணப்பிக்கவும்", "|Call|", "’s", "😀"]) {
      expect(shown(`https://a.sg/apply?id=1${after}`)).toBe(link + after);
    }
  });

  it("keeps brackets that are part of a web address, and not the ones around it", () => {
    const url = "https://www.ecda.gov.sg/fee-assistance-scheme-(kifas)";
    for (const address of [url, `${url}/other-fees`]) {
      expect(shown(`Details: ${address}.`)).toBe(`Details: [${address}](${address}).`);
      expect(shown(`KiFAS (${address})`)).toBe(`KiFAS ([${address}](${address}))`);
      expect(shown(`详情：${address}。`)).toBe(`详情：[${address}](${address})。`);
    }
  });

  it("leaves links and code that are already Markdown alone", () => {
    expect(shown("[Apply](https://example.sg/apply)")).toBe("[Apply](https://example.sg/apply)");
    expect(shown("[www.example.sg](https://example.sg/apply)")).toBe("[www.example.sg](https://example.sg/apply)");
    expect(shown("[Apply [here]](https://example.sg/apply)")).toBe("[Apply [here]](https://example.sg/apply)");
    expect(shown("<https://example.sg>")).toBe("[https://example.sg](https://example.sg)");
    expect(shown("`https://example.sg`")).toBe("<code>https://example.sg</code>");
    expect(shown("```\nhttps://example.sg\n```")).toBe("<pre><code>https://example.sg\n</code></pre>");
  });

  it("keeps the bold around a link, also where the words beside it touch it", () => {
    expect(shown("Visit **www.cpf.gov.sg** to apply")).toBe("Visit **[www.cpf.gov.sg](https://www.cpf.gov.sg)** to apply");
    expect(shown("请致电**6123 4567**查询")).toBe("请致电**[6123 4567](tel:61234567)**查询");
    expect(shown("**电话：6123 4567**查询")).toBe("**电话：[6123 4567](tel:61234567)**查询");
    expect(shown("**1800-222-0000**க்கு அழைக்கவும்")).toBe("**[1800-222-0000](tel:18002220000)**க்கு அழைக்கவும்");
    expect(shown("请访问**https://a.sg/apply**查看详情")).toBe("请访问**[https://a.sg/apply](https://a.sg/apply)**查看详情");
  });

  it("does not mistake money, postcodes, years or long reference numbers for phone numbers", () => {
    for (const text of ["$3,600 and below", "Singapore 159053", "born 1965 to 1979", "UEN 201812345678", "$80000000", "from 2024-2025", "Blk 3015-3019 Ubi Road", "Income 3000-6000", "Income 6000-8500", "Registration 33445566A"]) {
      expect(shown(text)).toBe(text);
    }
  });
});
