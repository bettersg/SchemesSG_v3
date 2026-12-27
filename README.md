# SchemesSG

**Find help in Singapore by describing your situation.**

SchemesSG is a free, open-source app that brings government and community assistance into one catalogue. Compare schemes in chat and find the provider’s instructions for applying.

**[Try SchemesSG](https://schemes.sg/)** · [Browse schemes](https://schemes.sg/catalog) · [Get started](#get-started) · [How it works](#how-it-works) · [Contributing](#contributing)

https://github.com/user-attachments/assets/d1e4b669-e0b8-4749-bd82-376ad3c9d8fb

## Try the chat

Start with the same question as the desktop demo. [Open SchemesSG](https://schemes.sg/)

> My mother needs help bathing and dressing. What support is available for her care at home in Singapore? Keep it brief.

Then ask a follow-up in the same conversation.

> Which two schemes should I look at first if I need help paying for home care? Show only those two cards.

Look for the two scheme cards beside the chat. Open **How I found these** to see how the assistant narrowed the results.

## What SchemesSG does

Assistance programmes in Singapore are spread across government agencies and community organisations. SchemesSG helps people find options for themselves and gives family members, social workers, and volunteers a place to look up and share schemes.

- **Ask in your own words.** Describe a need such as paying for home care or finding employment support. The assistant can ask for more detail and uses the conversation to refine its suggestions.
- **Work out which scheme fits.** Compare what each scheme covers, who qualifies, and how to apply. Check the linked provider page for current requirements and to apply.
- **Browse by category or area.** Open a scheme to read its benefits, eligibility, and application details in one place. [Browse schemes](https://schemes.sg/catalog)

## Get started

### Run the frontend

Install Git and Node.js 24. [Download Node.js](https://nodejs.org/)

```sh
git clone --branch stg https://github.com/bettersg/SchemesSG_v3.git schemes-sg
cd schemes-sg/frontend
npm ci
npm run dev -- --hostname 127.0.0.1
```

Open the landing page to work on the interface without cloud credentials. [localhost:3000](http://localhost:3000/)

### Verify a chat search locally

From `frontend/`, run the browser test below. It starts its own local app and checks that a chat search streams a reply and shows two scheme cards using sample data. It runs without cloud credentials.

```sh
npm run test:e2e:install
npm run test:e2e -- --project=chromium e2e/landing-results.spec.ts
```

### Run tests

From `frontend/`, run `npm test` for Vitest unit and integration tests. To run the Python backend suite, install uv and run these commands from the repository root. Both suites use fixtures and run without cloud credentials. [Install uv](https://docs.astral.sh/uv/getting-started/installation/) · [Verification guide](docs/verification.md)

```sh
cd backend
uv sync --locked
uv run --frozen pytest
```

### Connect to live development data

To work on live chat, search, or the catalogue, install uv, Docker Compose, and the Google Cloud CLI. Ask a maintainer for access to the development project and for the development Firebase service account file. Save it as `backend/functions/creds.json` in your primary checkout. From the root of that checkout, sign in and load the development configuration and runtime secrets. [Development setup](docs/smoke-testing.md)

```sh
gcloud auth login
(cd backend && uv run python scripts/pull_secrets.py dev)
```

In the checkout you are testing, run `npm ci` and `npm run test:e2e:install` from `frontend/`. Then run this command from the repository root to start the app stack and check that search returns real development results.

```sh
./scripts/smoke-dev-search.sh
```

For an interactive backend session with hot reload, start Docker Compose from `backend/` in the checkout with the development config. Run the frontend in a second terminal from the same checkout. [Backend setup](backend/README.md#getting-started)

```sh
cd backend
docker compose -f docker-compose-firebase.yml up --build
```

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
