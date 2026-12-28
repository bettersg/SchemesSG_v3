# Add feedback

## 1. Get the feedback

**From the website form (Firestore).** Read the "Last import" date in the Feedback Hub, under "How to add feedback". This reads production, so confirm the user wants an import if they haven't asked for one. Then, from the repository root:

```bash
uv run --script skills/feedback-and-priorities/scripts/website_feedback.py <last import date, YYYY-MM-DD>
```

It only reads. It never asks for names or emails, and masks contact details in the text. If it reports a login or access problem, tell the user what it says (`setup.md` has the details). They can still paste feedback, or ask a maintainer to run the import.

**From anything else.** Use what they pasted, attached or linked. If the date or who it's from is unclear and you can't work it out, ask once.

## 2. Turn it into rows

One row per distinct point, because each point may lead to a different issue. A partner email with four complaints is four rows.

| Property | Fill in |
|---|---|
| Feedback | The point in one plain sentence, under about 12 words |
| Detail | A short quote or summary, plus anything you checked. For the public, summarise |
| From | The partner or team. "Member of the public" for anyone else |
| Source, Themes | Existing options only |
| Date | When it was said, not today |
| Link | Where the original is, if there is a link. Not the GitHub issue |
| Issue | The matching Priorities row, if one fits |
| Status | Triaged when it has an Issue. New when it needs a reply or a decision. Done when it is already fixed |

Leave the old Priority and GitHub issue columns empty. The linked Issue covers both.

Before proposing rows:

- **Don't count one voice twice.** Compare with existing Feedback rows. A different person making the same point is a new row, and raises the score. The same person or partner repeating it isn't: suggest adding the new date and any new evidence to their existing row's Detail instead, and tell the user it's still happening. If the linked issue is Done, that means the fix didn't work, so suggest reopening it.
- **Check claims you can check.** Open the live page or listing. "The link is broken" may already be fixed, and a wrong listing needs confirming.
- **Leave out messages with nothing to act on**, such as "good job", tests and spam. Say how many.

## 3. Match each row to an issue

Search Priorities first, then open and closed GitHub issues. Pick an issue only if fixing it would resolve the feedback.

- **On the page:** link it. More feedback raises its score by itself.
- **On GitHub but not the page:** suggest adding it, with ratings.
- **Closed, but the problem is back:** suggest reopening it, and say what the evidence is.
- **No match, and it needs work:** suggest a new issue.
- **No work needed** (a question, praise with a request, an API enquiry): no issue. Say who should reply.

## 4. Show it, then wait

Show the rows, updates to existing rows, what you left out and why, and each suggested issue with its ratings and score. Put anything that could harm someone first. Create nothing until they say yes.

## 5. Save it

After a yes, in this order so links exist when you need them:

1. **New GitHub issues.** Describe the problem and the result, not how to build it:

   ```markdown
   ## Problem           what happens, who it affects, the evidence with dates
   ## User story        As a ..., I want ..., so that ...
   ## Outcome           what is true when it's done
   ## Acceptance criteria   3 to 8 checkboxes, each something a tester can see pass or fail
   ## Out of scope      with links to issues that cover it
   ## Source            the Feedback Hub entry
   ```

   If nobody has reproduced a bug, say so and make reproducing it the first criterion. Label with the type (`bug`, `enhancement` or `Data Operations`), the priority that matches the score, and `needs-triage`. Don't add language labels.
2. **Priorities rows** for new issues: a plain-language title, GitHub issue, Why it matters (one or two facts), both ratings, and all three grid rows in Show in grid.
3. **Feedback rows**, linked to their Issue, and updates to existing rows.
4. **GitHub priority labels** for existing issues whose new feedback moved their score into another band.
5. For a website import, set "Last import" to today.

## 6. Report

```markdown
**Added:** N rows, N linked to existing issues, N new issues
**Moved up:** title (#123), from Later to Do next
**Left out:** N, and why
**Needs a person:** messages to read or reply to
```
