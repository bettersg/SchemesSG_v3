---
name: sync-priorities
description: Sync the team's "What to work on first" Notion page with GitHub issues, and review it. Copies status, assignee and closing date from GitHub, moves finished work to Shipped, marks its feedback Done, and lists what needs a decision and which partners to tell. Use this whenever someone asks to sync or update priorities, refresh the Notion page or grid, check what shipped or what is in progress, find issues that were fixed but never closed, add new GitHub issues to the page, or run the fortnightly priorities review, even if they don't mention Notion.
---

# Sync priorities

Each fact has one home, so nobody updates the same thing twice:

- **GitHub** decides status, assignee and closing date. The sync copies these.
- **Notion** decides the ratings and effort. People set these, so a sync never changes them.

The page is [What to work on first](https://app.notion.com/p/44427af8a0d78170a88eec580acc7a80). You need `gh` signed in, and Notion tools with access to that page. If either is missing, say which and stop, because half a sync leaves the page wrong.

## Question or sync?

If someone only asks something ("what shipped?", "what's in progress?"), do steps 1 and 2, answer from the result, and change nothing. People don't expect a question to edit a shared page. Say if the page is out of date and offer to sync it.

If they ask to sync, update or review, do every step.

## Sync

### 1. Read the page

Fetch the page. Note the "Last synced with GitHub" date and the two databases: **Priorities** (one row per issue) and **Importance and effort** (the grid, three rows). The Priorities schema links to the **Feedback** database.

Query every Priorities row, following pagination, and save them as a JSON list in a new temporary folder:

| Key | Priorities property |
|---|---|
| `url` | the row's own URL |
| `issue_url` | GitHub issue |
| `title` | Issue |
| `status` | Status |
| `assigned` | Assigned to |
| `closed_on` | Closed on (start date) |
| `bad` | How bad is it? |
| `who` | Who does it affect? |
| `feedback_count` | number of linked Feedback rows |
| `in_grid` | number of linked Show in grid rows |

### 2. Compare with GitHub

This only reads GitHub. Run it from the repository root:

```bash
uv run --no-project skills/sync-priorities/scripts/plan.py <folder>/rows.json --since <last synced date, YYYY-MM-DD>
```

It reads "Closes #123" in pull request text because pull requests here merge to `stg`, and GitHub only links issues for the default branch.

### 3. Copy the facts

Apply every `notion_updates` entry without asking, since it only repeats what GitHub says. In `set`, `status`, `assigned` and `closed_on` go to the properties above. An empty value clears the property. For `in_grid`, link all three grid rows when true and none when false; the grid's own formulas choose the box.

When a row becomes Done, also set its linked Feedback rows to Done. Leave feedback that is already Not planned, because someone decided that. When a row becomes Not planned or was reopened, leave its feedback alone and mention it, because a person should decide what to say.

Then set the "Last synced with GitHub" date to today and delete the temporary folder.

### 4. Ask about the rest

These need judgement. Put them in one message with your suggestion for each, and wait for a yes:

- **`merged_but_open`**: the fix merged but the issue is open. Merged to `stg` isn't live yet, so check the acceptance criteria and that the change is on `origin/main` before suggesting it be closed.
- **`label_changes`**: the GitHub priority label doesn't match the score.
- **`not_rated`**: suggest both ratings, with evidence.
- **`new_issues`**: suggest adding only what a user or partner would notice. Leave out tests, CI, dependencies and refactoring, which would bury the work that matters.
- **`problems`**: explain what is wrong.

To add an issue, set a plain-language title, the GitHub issue, Why it matters (one or two facts), both ratings, any linked Feedback, and Show in grid. Leave Effort blank, because developers estimate it.

### 5. Report

Keep it short, and leave out empty sections:

```markdown
**Shipped:** title (#123), ...
**Started:** title (#123, assignee), ...
**Dropped or reopened:** title (#123), and what to do about its feedback
**Tell these partners:** partner: what was fixed
**Needs your decision:** numbered list, each with your suggestion
```

Partners to tell are the From values on feedback behind newly shipped issues where Source is Partner. A closed issue isn't always live, and telling a partner too early costs trust. Run `git fetch origin main`, then look for the fix on `origin/main` (search its history for the issue or pull request number, or look for the release comment on the issue). If you can't find it, say so and ask the user to check the live site before telling anyone.

## Fortnightly review

Sync first, then add:

- Do first has more than five issues: suggest which don't really risk harm.
- Later issues over six months old with no feedback in that time: suggest closing them as not planned.
- Large issues with nobody assigned.

## Keep it safe

- This repository and its issues are public. Keep partner names, personal details and feedback from the public in Notion. In GitHub, partners are "Partner A", "Partner B" and so on.
- Keep finished rows. The Shipped tab is the history.
- `score()` and `wanted_labels()` in `scripts/plan.py` copy the Score formula in Notion. If one changes, change the other and run `scripts/plan.py --self-check`.
