---
name: priorities-add
description: "Add a GitHub issue to the What to work on first page, with a suggested rating."
argument-hint: "[issue number]"
disable-model-invocation: true
---

Read `skills/feedback-and-priorities/SKILL.md` from the repository root, then take the issue number given with this command, or ask for it. Read the issue. If it's already on the page, say so and offer to review its rating. Otherwise suggest both ratings with evidence and show the score. After a yes, add its Priorities row and set its GitHub priority label, as in step 5 of `skills/feedback-and-priorities/references/add-feedback.md`.

## Next command

End every reply with one line, `**Next:** /command, because ...`. Use the first that fits, and don't run it yourself. In Codex, write `$` instead of `/`.

- Waiting for their answer: reply to the list first, then the command below that will fit.
- Added, or already on the page: `/priorities-sync`, to copy its status and assignee from GitHub.
