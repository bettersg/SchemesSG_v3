import { describe, expect, it } from "vitest";
import { linkContacts } from "./link-contacts";

describe("linkContacts", () => {
  it("links the emails, phone numbers and web addresses typed in scheme text", () => {
    expect(linkContacts("Email tss@sgenable.sg.")).toBe("Email [tss@sgenable.sg](mailto:tss@sgenable.sg).");
    expect(linkContacts("Call 6448 6658 or 1800 2744 788.")).toBe("Call [6448 6658](tel:64486658) or [1800 2744 788](tel:18002744788).");
    expect(linkContacts("+65 6305 9620")).toBe("[+65 6305 9620](tel:+6563059620)");
    expect(linkContacts("Call 6797-6797")).toBe("Call [6797-6797](tel:67976797)");
    expect(linkContacts("visit www.tinklefriend.sg. For more")).toBe("visit [www.tinklefriend.sg](https://www.tinklefriend.sg). For more");
    expect(linkContacts("(https://example.sg/apply?id=1)")).toBe("([https://example.sg/apply?id=1](https://example.sg/apply?id=1))");
  });

  it("ends a web address before the text or table border that follows it without a space", () => {
    const link = "[https://a.sg/apply?id=1](https://a.sg/apply?id=1)";
    for (const after of ["，查询电话请看官网。", "。", "申请", "இல் விண்ணப்பிக்கவும்", "|Call|", "’s", "😀"]) {
      expect(linkContacts(`https://a.sg/apply?id=1${after}`)).toBe(link + after);
    }
  });

  it("leaves links that are already Markdown alone", () => {
    for (const text of ["[Apply](https://example.sg/apply)", "[a@b.sg](mailto:a@b.sg)", "<https://example.sg>", "[Apply [here]](https://example.sg/apply)", "`https://example.sg`"]) {
      expect(linkContacts(text)).toBe(text);
    }
  });

  it("keeps the bold around a web address", () => {
    expect(linkContacts("Visit **www.cpf.gov.sg** to apply")).toBe("Visit **[www.cpf.gov.sg](https://www.cpf.gov.sg)** to apply");
  });

  it("does not mistake money, postcodes, years or long reference numbers for phone numbers", () => {
    for (const text of ["$3,600 and below", "Singapore 159053", "born 1965 to 1979", "UEN 201812345678", "$80000000", "from 2024-2025", "Blk 3015-3019 Ubi Road", "Income 3000-6000", "Registration 33445566A"]) {
      expect(linkContacts(text)).toBe(text);
    }
  });
});
