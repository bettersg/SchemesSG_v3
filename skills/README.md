# Agent skills

Skills that every contributor's coding agent should follow for Schemes.sg copy,
translations and planning. Each skill folder holds a `SKILL.md` and any files it
points to. Vendored skills also keep the upstream `LICENSE`.

- `sgds-writing/`: English copy style.
- `translation/`: translating the frontend with Lingui.
- `feedback-and-priorities/`: adding feedback to Notion, and keeping the "What to
  work on first" page in step with GitHub. Written here, not vendored. First
  time? See the
  [runbook](../docs/feedback-and-priorities-runbook.md).

## Vendored skills

Copied at a fixed commit so an upstream change can't alter agent behaviour
unnoticed. To update one, copy the folder again from a newer commit, review the
diff, and update the commit below.

| Skill | Upstream | Commit | Licence |
|---|---|---|---|
| `sgds-writing` | [govtechsg/sgds-web-component](https://github.com/govtechsg/sgds-web-component/tree/master/skills/sgds-writing) | `9a9f92b` | MIT |
| `translation/lingui-best-practices` | [lingui/skills](https://github.com/lingui/skills/tree/main/skills/lingui-best-practices) | `2be6e69` | MIT |
| `translation/enhanced-message-context` | [lingui/skills](https://github.com/lingui/skills/tree/main/skills/enhanced-message-context) | `2be6e69` | MIT |
| `translation/find-unwrapped-strings` | [lingui/skills](https://github.com/lingui/skills/tree/main/skills/find-unwrapped-strings) | `2be6e69` | MIT |

## How agents use them

These skills are read on demand, not loaded automatically. `AGENTS.md` tells
agents to open the matching `SKILL.md` only when the task calls for it, such as
writing or translating copy, or adding feedback. Don't link this folder into an
agent's own skills directory (`.claude/skills/`, `.agents/skills/`): that lets
the agent apply them to unrelated work.

## Commands

`.agents/skills/` holds short commands, such as `/priorities-sync`, that open the
right playbook. `.claude/skills/` links to them for Claude Code. They only run
when someone types them: each sets `disable-model-invocation: true` and, for
Codex, `allow_implicit_invocation: false`. Keep the steps in the playbook, not
the command.

## Matt Pocock’s skills

Codex discovers the project’s copy of Matt Pocock’s engineering and productivity
skills in [`.agents/skills/matt-pocock/`](../.agents/skills/matt-pocock/).
Type `$ask-matt` in Codex to choose a workflow. The skills use this repo’s
[GitHub Issues](../docs/agents/issue-tracker.md),
[triage labels](../docs/agents/triage-labels.md), and
[domain docs](../docs/agents/domain.md).

The bundle contains the 27 skills listed in the upstream release manifest,
including their references and invocation settings. It is pinned to
[`v1.3.2` (`d1478fcb`)](https://github.com/mattpocock/skills/tree/d1478fcb140db0b93c0c8df17bcfd311844749d0)
and includes the [MIT license](../.agents/skills/matt-pocock/LICENSE).
