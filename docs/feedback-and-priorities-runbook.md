# Feedback and priorities runbook

How to add feedback to the [Feedback Hub](https://app.notion.com/p/41527af8a0d7816cb45af6b4a233782f) and keep [What to work on first](https://app.notion.com/p/44427af8a0d78170a88eec580acc7a80) up to date. You type a command in your coding agent, and it does the steps.

## First time

1. Clone the repo, then run `git switch stg && git pull`. Commands reach `main` only after a release.
2. Open the repo's top folder in your coding agent.
3. Run `/feedback-setup`. It checks your tools and access, and tells you how to fix each gap.

In Codex, type `$` instead of `/`, for example `$feedback-setup`. If a command isn't listed, pull `stg` and restart the agent.

## Commands

| Command | Use it to | When |
|---|---|---|
| `/feedback-setup` | Check your tools and access | First time, or when something fails |
| `/feedback-add` | Add an email, chat, PDF or notes. Paste or attach it after the command | When it arrives |
| `/feedback-import` | Import new website form messages. Needs access to live feedback | Every 2 weeks |
| `/priorities-sync` | Update status, assignees and shipped work from GitHub, size new issues, and tidy stale issues and pull requests | Weekly |
| `/priorities-add 123` | Add GitHub issue 123 with a suggested rating | As needed |
| `/priorities-shipped` | See what shipped and which partners to tell. Add a date to look further back | Before updating partners |
| `/priorities-cleanup` | Sync, then tidy both pages | Every 2 weeks |
| `/feedback-catchup` | Import, sync and clean up in one go | Instead of running the three separately |

Not sure where to start? The usual order is:

1. `/feedback-add` or `/feedback-import`
2. `/priorities-sync`
3. `/priorities-shipped`, if anything shipped
4. `/priorities-cleanup`, every 2 weeks

## What happens when you run one

1. The agent reads Notion and GitHub.
2. It copies plain facts from GitHub, such as status and assignee, without asking. Whoever opened a pull request for an issue counts as assigned. It also fills in a blank Effort and says why, so a developer can correct it.
3. It shows everything else as a numbered list: new rows, ratings, labels, issues to add or close, and GitHub comments, assignments or pull requests to close.
4. Reply "yes to all", or say which numbers to change or skip. GitHub actions are numbered separately and need their numbers, because they're public. Nothing on the list is saved before that.
5. It reports what changed and what needs a person.
6. It ends with **Next:** and the command to run after this one. It never runs that command by itself.

Before you say yes, check that no names, contact details or case details are in the rows. If it says someone may be in danger, read the original message first.

## If something goes wrong

| Problem | Do this |
|---|---|
| A tool or login is missing | Run `/feedback-setup` |
| The Notion pages can't be found | Sign in to the Better.sg workspace, or ask a maintainer to share them |
| No access to live feedback | Ask a maintainer to run `/feedback-import` |
| It stopped halfway | Run the same command again. It compares with what is already there |
| It saved something wrong | Open the row in Notion and use its page history, or correct it by hand |

The full steps are in [`skills/feedback-and-priorities`](../skills/feedback-and-priorities/SKILL.md).
