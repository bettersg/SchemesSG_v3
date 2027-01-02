# Citations

For writing them by hand. The deployed agent adds them in code (`app/services/citations.py`), by the same rules.

A citation is an ordinary Markdown link whose text is only a number:

`[1](https://example.sg/factsheet.pdf#page=2 "Fact sheet for community partners (2022), page 2")`

- Put it at the end of the bullet, step or line, after the full stop if there is one. In a paragraph of the description, put it
  at the end of the sentence. Never in the middle of a sentence. Two sources: `[2](...) [3](...)`.
- Number in reading order: description, then eligibility, then how_to_apply. The same address keeps its number.
- The name in quotes is what the reader sees: what the document is, with its year and page. No double quotes inside it.
- For a PDF, end the address with `#page=N`, the page that holds the fact.
- A child page of the listing's own link is another page: cite it. Don't cite the listing's own link, or a page that the same
  field already links by name. A plain "contact them to ask" line or an emergency helpline needs none.
- In eligibility and how_to_apply, cite every line that holds such a fact, even when the line above cites the same source. In the
  description, several sentences in a row from the same source need it once, after the last one. In a line with several facts,
  check that the source, and the PDF page, supports each one.
- Never cite a test copy of a site, such as an address that starts with dev. or staging. Say in the notes that the text comes from one.
- Links that people act on, such as forms and portals, stay in the sentence as named links. They are not citations.
- Every citation needs proof from the same address, and every outside source in the proof needs a citation.
- Citations don't count towards the word limits. They do count towards the 2,900 characters that the Slack form holds.

```
Safe Place gives pregnant women a place to stay, counselling and help to plan for the baby. Residents share a home with staff on site day and night. [1](https://lakeside.org.sg/our-services/safe-place/ "Lakeside Family Services: Safe Place") It has helped more than 100 women since 2018. [2](https://safeplace.org.sg/wp-content/uploads/2022/11/Safe-Place-FACT-SHEET-FOR-COMMUNITY-PARTNERS-2022.pdf#page=1 "Fact sheet for community partners (2022), page 1")
```

```
- Women with an unsupported pregnancy, usually no more than 32 weeks pregnant [1](https://safeplace.org.sg/wp-content/uploads/2022/11/Safe-Place-FACT-SHEET-FOR-COMMUNITY-PARTNERS-2022.pdf#page=2 "Fact sheet for community partners (2022), page 2")
- Any marital status, age, income, race or religion. Those under 18 need a parent's consent [2](https://lakeside.org.sg/our-services/safe-place/ "Lakeside Family Services: Safe Place") [3](https://safeplace.org.sg/wp-content/uploads/2026/08/IR_Intake-Assessment-Form-2026.docx-1.pdf#page=1 "Referral and intake form (2026), page 1")
```
