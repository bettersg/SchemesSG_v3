# Agent skills

Open the relevant playbook for user-facing copy or translation work.

- [SGDS writing](sgds-writing/SKILL.md) for English labels, errors, FAQ or page copy.
  Vetted copy and legal markdown take precedence. Flag wording conflicts.
- [Lingui](translation/lingui-best-practices/SKILL.md) when adding, changing or
  moving translatable strings. The catalogs live in `frontend/src/locales/`.
- [Translator context](translation/enhanced-message-context/SKILL.md) for new
  or ambiguous messages.
- [Translation coverage](translation/find-unwrapped-strings/SKILL.md) when
  auditing for untranslated strings before release.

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

Keep these skills in the repository and open them on demand. Installing them
in a personal skills directory would extend their scope to unrelated work.
