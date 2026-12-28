---
name: feedback-import
description: "Import new website form messages into the Feedback Hub."
disable-model-invocation: true
---

Read `skills/feedback-and-priorities/SKILL.md` from the repository root, then follow `skills/feedback-and-priorities/references/add-feedback.md`, getting the feedback from the website form. Running this command is the user asking for the import.

## Next command

End every reply with one line, `**Next:** /command, because ...`. Use the first that fits, and don't run it yourself. In Codex, write `$` instead of `/`.

- Waiting for their answer: reply to the list first, then the command below that will fit.
- No access to live feedback: ask a maintainer to run `/feedback-import`, and run `/priorities-sync` meanwhile.
- Imported, or no new messages: `/priorities-sync`, to bring the page up to date with GitHub.
