# Sync with GitHub

For a question such as "what shipped?", do steps 1 and 2, answer from the result, and say if the page is out of date. Change nothing.

## 1. Read the page

Fetch "What to work on first" and note the "Last synced with GitHub" date. Query every Priorities row, following pagination, and save them as a JSON list in a new temporary folder:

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
| `effort` | Effort |
| `feedback_count` | number of linked Feedback rows |
| `last_feedback` | newest Date among them (only needed for a clean-up) |
| `in_grid` | number of linked Show in grid rows |

## 2. Compare with GitHub

This only reads GitHub. From the repository root:

```bash
uv run --script skills/feedback-and-priorities/scripts/plan.py <folder>/rows.json --since <last synced date, YYYY-MM-DD>
```

It reads "Closes #123" in pull request text because pull requests here merge to `stg`, and GitHub only links issues for the default branch.

`assigned` lists the issue's assignees, then anyone who opened an open or merged pull request that closes it, so work shows on the page even when nobody assigned themselves. Bots and release pull requests from `stg` don't count. On closed issues it only adds names, so credit already given stays. A row set to In progress by hand stays that way only while someone is assigned.

## 3. Copy the facts

Apply every `notion_updates` entry without asking, since it only repeats what GitHub says. An empty value clears the property. For `in_grid`, link all three grid rows when true and none when false; the grid's formulas choose the box.

For each `not_sized` row, set Effort without asking: Small (up to 2 days), Medium (up to 2 weeks) or Large (more than 2 weeks). Read the issue and the code it would touch; an open pull request's size is the best evidence. Never change an Effort someone already set. List each one in the report with its reason, so a developer can correct it.

When a row becomes Done, set its linked Feedback rows to Done too. Leave feedback that is already Not planned, because someone decided that. When a row becomes Not planned or was reopened, leave its feedback alone and mention it, because a person should decide what to say.

Set "Last synced with GitHub" to today and delete the temporary folder.

## 4. Ask about the rest

These need judgement. Put them in one message with your suggestion for each, and wait for a yes:

- **`merged_but_open`**: the fix merged but the issue is open. Merged to `stg` isn't live yet, so check the acceptance criteria and that the change is on `origin/main` before suggesting it be closed.
- **`label_changes`**: the GitHub priority label doesn't match the score.
- **`not_rated`**: suggest both ratings, with evidence.
- **`new_issues`**: suggest adding only what a user or partner would notice. Leave out tests, CI, dependencies and refactoring, which would bury the work that matters. Add them as in `add-feedback.md`, step 5. Name the ones you left out in one line of the report, not as decisions.
- **`problems`**: explain what is wrong.

### GitHub housekeeping

List these after the page items, numbered on their own. "Yes to all" covers only the page items, including priority labels, which notify nobody and are easy to undo. Ask for these by number, because commenting on, closing or unassigning someone's work is public and hard to undo. Before suggesting one, read the latest comments and reviews with `gh issue view <n> --comments` or `gh pr view <n> --comments`. Common practice in open source projects is to ask before closing anything, never close work that is waiting on the team, and thank people. `me` in the output is the user's GitHub login: for their own issues and pull requests, ask in your reply instead of commenting.

- **`assign_pr_authors`**: someone opened a pull request for an issue they aren't assigned to. If someone else is already assigned, name both and ask the user who should own it. Otherwise suggest assigning the author on GitHub, so others see it's taken. GitHub only allows assigning people who have access or have commented on the issue, so check first: `gh api repos/bettersg/SchemesSG_v3/issues/<n>/assignees/<login>` succeeds only if they can be. If not, leave it, since the page already credits them.
- **`mentioned_by_prs`**: a pull request opened or merged since the last sync mentions an open issue without "Closes #123". Read what the pull request did for the issue. If it fixed the issue and the fix is on `origin/main`, suggest closing the issue with a comment naming the pull request. Otherwise suggest a comment saying what the pull request did and what's left, so the issue's history is in one place.
- **`stale_assignments`**: assigned, no pull request, and no activity for 2 weeks. Suggest asking the assignee whether they're still on it. If an earlier ask got no reply within a week, suggest unassigning them with thanks, so someone else can pick it up.
- **`stale_prs`**: no activity for 3 weeks. Check who has the next step. Waiting on a review means the team owes one, so suggest a reviewer, not closing. Waiting on its author means asking whether they need help. If an earlier ask got no reply within a week, suggest closing it with thanks, inviting them to reopen, and unassigning its issue. Never suggest merging, because merging stays with a maintainer. Flag a bot's pull request for a maintainer instead, and say when its `base` is `main`, because merging it there would skip `stg`.
- **`unlinked_prs`**: an open pull request that closes no issue. If it fixes an issue on the page, suggest a comment asking its author to add "Closes #123" to the description, so the page can track it. Ignore tests, CI, dependencies and refactoring.

Keep comments short and kind, and leave out partner names and personal details: write "a partner". For example: "Are you still working on this? No rush. If you've moved on, we'll unassign it so someone else can pick it up. Thanks for your help!"

## 5. Report

Leave out empty sections:

```markdown
**Shipped:** title (#123), ...
**Started:** title (#123, assignee), ...
**Sized:** title (#123): Small, because ...
**Left off the page:** title (#123): why, ...
**Dropped or reopened:** title (#123), and what to do about its feedback
**Tell these partners:** partner: what was fixed
**Needs your decision:** numbered list, each with your suggestion
```

Partners to tell are the From values on feedback behind newly shipped issues where Source is Partner. A closed issue isn't always live, and telling a partner too early costs trust. Run `git fetch origin main`, then look for the fix on `origin/main` (search its history for the issue or pull request number, or look for the release comment on the issue). If you can't find it, say so and ask the user to check the live site before telling anyone.
