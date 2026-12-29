# First-time setup

Set up only what the job needs. Run each check, and fix only what fails. The person signs in themselves; never ask for a password or token.

| Need | For | Check | If it fails |
|---|---|---|---|
| The latest `stg` branch | Everything | This folder exists after `git pull` | `git switch stg && git pull`. A new clone starts on `main`, which gets changes later |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | Sync, clean-up, website import | `uv --version` | Install it. It also fetches the right Python |
| Notion connected, with edit access to both pages | Everything | Fetch both pages linked in `SKILL.md` | See below |
| [GitHub CLI](https://cli.github.com), signed in | Everything | `gh auth status` | Install it, then `gh auth login` |
| Triage access or higher to the GitHub repo | Changing labels, closing issues | `gh api repos/bettersg/SchemesSG_v3 --jq .permissions.triage` prints `true` | Ask a maintainer |
| [Google Cloud CLI](https://cloud.google.com/sdk/docs/install), signed in, with access to live feedback | Website import only | `gcloud auth list` shows an active account | Install it, then `gcloud auth login` |

**Notion.** In Claude Code, run `claude mcp add --transport http notion https://mcp.notion.com/mcp`, then `/mcp` to sign in. For other agents, follow the [Notion guide](https://developers.notion.com/guides/mcp/get-started-with-mcp). Choose the Better.sg workspace when signing in. If the pages can't be found, the person is in another workspace or needs a maintainer to share them.

**Live feedback.** Access to the development project isn't enough. Most people don't need this: a maintainer can run the import. Someone who will do it regularly can ask a maintainer for the Cloud Datastore Viewer role on `schemessg`. That role can read the whole live database, so it's only for people trusted with it.

To test the scripts without any sign-in, run from the repository root:

```bash
uv run --script skills/feedback-and-priorities/scripts/plan.py --self-check
uv run --script skills/feedback-and-priorities/scripts/website_feedback.py --self-check
```
