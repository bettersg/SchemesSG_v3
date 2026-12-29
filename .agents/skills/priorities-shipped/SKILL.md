---
name: priorities-shipped
description: "List what shipped and which partners to tell. Changes nothing."
argument-hint: "[since date]"
disable-model-invocation: true
---

Read `skills/feedback-and-priorities/SKILL.md` from the repository root, then answer "what shipped?" as `skills/feedback-and-priorities/references/sync.md` describes for a question, since the date given with this command or the last sync. Include which partners to tell. Change nothing in Notion or GitHub.

## Next command

End every reply with one line, `**Next:** /command, because ...`. Use the first that fits, and don't run it yourself. In Codex, write `$` instead of `/`.

- The page is out of date: `/priorities-sync`.
- Partners to tell: tell them, then `/feedback-add` with what they reply.
- Otherwise: `/priorities-sync` in a week.
