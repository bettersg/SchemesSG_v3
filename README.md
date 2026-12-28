# SchemesSG

**Find help in Singapore by describing your situation.**

SchemesSG is a free, open-source app that brings government and community assistance into one catalogue. Compare schemes in chat and find the provider’s instructions for applying.

**[Try SchemesSG](https://schemes.sg/)** · [Browse schemes](https://schemes.sg/catalog) · [Get started](#get-started) · [How it works](#how-it-works) · [Contributing](#contributing)

https://github.com/user-attachments/assets/30b08677-a5e2-4e59-b446-487e61ca62ae

## Try the chat

Start with the same question as the desktop demo. [Open SchemesSG](https://schemes.sg/)

> A 70-year-old man lives alone and needs help with his daily expenses. What financial assistance can he get in Singapore?

Then ask a follow-up in the same conversation.

> Which two schemes should he look at first? Show only those two cards.

Look for the two scheme cards beside the chat. Open **How I found these** to see how the assistant narrowed the results.

## What SchemesSG does

Assistance programmes in Singapore are spread across government agencies and community organisations. SchemesSG helps people find options for themselves and gives family members, social workers, and volunteers a place to look up and share schemes.

- **Ask in your own words.** Describe a need such as paying for home care or finding employment support. The assistant can ask for more detail and uses the conversation to refine its suggestions.
- **Work out which scheme fits.** Compare what each scheme covers, who qualifies, and how to apply. Check the linked provider page for current requirements and to apply.
- **Browse by category or area.** Open a scheme to read its benefits, eligibility, and application details in one place. [Browse schemes](https://schemes.sg/catalog)

## Get started

### Set up with a coding agent

Copy this prompt into your coding agent.

```text
Run the full SchemesSG app locally with Docker. If you need to clone it, use the stg branch at
https://github.com/bettersg/SchemesSG_v3
Read AGENTS.md and follow “Run the full app with Docker” in README.md.
Check the required tools and tell me when I need to sign in or ask for development access.
Pull the development config and start the Docker stack once access is ready.
Open http://localhost:3000 and submit this test query.

“A 70-year-old man lives alone and needs help with his daily expenses. What financial assistance can he get in Singapore?”

Confirm that the app opens and the chat returns an answer with scheme cards.
```

### Clone the repository

```sh
git clone --branch stg https://github.com/bettersg/SchemesSG_v3.git schemes-sg
cd schemes-sg
```

### Run the frontend

Install Node.js 24. [Download Node.js](https://nodejs.org/)

```sh
cd frontend
npm ci
npm run dev -- --hostname 127.0.0.1
```

Open the landing page to work on the interface without cloud credentials. [localhost:3000](http://localhost:3000/)

From `frontend/`, run `npm test`. The verification guide covers browser and backend tests. [Verification guide](docs/verification.md)

### Run the full app with Docker

Install Docker with Compose and Buildx, uv, and the Google Cloud CLI. Ask a maintainer to add you to [schemessg-dev@better.sg](https://groups.google.com/a/better.sg/g/schemessg-dev) and confirm you can list secrets in the development project. Project Viewer includes that permission. Run the setup once from the repository root.

```sh
gcloud auth login
(cd backend && uv run --no-project python scripts/pull_secrets.py dev --docker)
```

The setup generates the config and Firebase credential Docker needs. The startup command checks they belong to the development project before it starts the stack.

```sh
uv run --no-project python scripts/dev-stack.py up
```

Open the app at [localhost:3000](http://localhost:3000/). Stop the stack with `uv run --no-project python scripts/dev-stack.py down`. [Development smoke test](docs/smoke-testing.md)

## How it works

The Next.js app streams the chat response and updates the scheme cards. The chat agent runs in Firebase Functions and can search the catalogue, retrieve scheme details, or open a provider’s page. Search combines Firestore vector search with keyword ranking to match both a description of someone's needs and a specific scheme or agency name. [Chat agent](backend/functions/agent/) · [Search code](backend/functions/search/)

When someone suggests a scheme, the catalogue processor reads the provider’s page and extracts details for a volunteer to review before publication. A scheduled job checks for broken links and refreshes the search index. [Data maintenance guide](docs/data-changes.md)

### Project structure

| Directory | What you will find |
| --- | --- |
| [`frontend/`](frontend/) | Next.js pages, the chat interface, the catalogue, and browser tests. |
| [`backend/functions/`](backend/functions/) | Python Firebase Functions for chat, search, feedback, and scheduled jobs. The chat agent uses Azure OpenAI and LangGraph. |
| [`backend/scheme-processor/`](backend/scheme-processor/) | Cloud Run service that reads provider pages and extracts scheme details for review. |
| [`backend/scripts/`](backend/scripts/) | Scripts for maintaining scheme data and loading environment configuration. |
| [`docs/`](docs/) | Notes on verification, data changes, and architectural decisions. |

### Environments

Merging into `stg` deploys the development environment. Maintainers promote `stg` to `main` to deploy production. [Development site](https://schemessg-v3-dev.web.app/) · [Production site](https://schemes.sg/) · [Configuration and secrets](backend/AGENTS.md#secrets)

## Contributing

SchemesSG is built by volunteers with better.sg. [About better.sg](https://better.sg/)

- **Add or correct a scheme.** Send a missing scheme with a link to its provider. For a correction, use the feedback link on the scheme page. [Suggest a scheme](https://schemes.sg/contribute/)
- **Improve the app.** Browse issues for chat, search, accessibility, or translation work. For a bug report, tell us what you tried, what happened, and what you expected. [Open issues](https://github.com/bettersg/SchemesSG_v3/issues)

For code changes, fork the repository with `stg` included. Branch from `stg`, push to your fork, and open a pull request against `stg`. Describe what changed and how you verified it. [Fork on GitHub](https://github.com/bettersg/SchemesSG_v3/fork) · [Pull request template](pull_request_template.md) · [Verification guide](docs/verification.md)

## Licence

Released under the MIT licence. [MIT licence](LICENSE)
