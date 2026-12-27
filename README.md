# SchemesSG

SchemesSG is a free, open-source app for finding government and community assistance in Singapore. Tell the chat assistant what you need help with, then explore relevant schemes, check who qualifies, and find out how to apply.

[Try SchemesSG](https://schemes.sg/) · [How it works](#how-it-works) · [Get started](#get-started) · [Contributing](#contributing)

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/schemes-demo-still.png">
  <img src="docs/images/schemes-demo.gif" alt="Desktop chat about home care with two shortlisted scheme cards and application steps from the provider">
</picture>

In this example, a caregiver asks about help paying for care at home. The assistant searches the catalogue, narrows the results to two options on request, and checks the provider's website for how to apply. [Open the full-size demo](docs/images/schemes-demo.gif)

## What SchemesSG does

Assistance programmes in Singapore are spread across government agencies and community organisations. It can be hard to know where to look or which terms to search for. SchemesSG brings those programmes into one place for people looking for help and for family members, social workers, and volunteers helping someone else.

- **Search by describing your situation.** Ask in your own words. The assistant can ask for more detail when it needs it, find relevant schemes, and show matching cards beside the conversation.
- **Compare options and check the next step.** Ask a follow-up about which scheme to start with, who qualifies, or how to apply. The assistant uses the conversation so far, can open provider pages for details, and links to its sources. Check the provider's page for current requirements and to apply.
- **Browse the catalogue.** Explore schemes by category or area and open individual listings to see benefits, eligibility, and application details. [Browse schemes](https://schemes.sg/catalog/)

## How it works

- **Chat agent.** The assistant decides when to search, look up a scheme, or read a provider's page. The app shows its search steps and streams the answer. You can ask it to refine the results in the same conversation. [Chat agent](backend/functions/agent/) · [Chat interface](frontend/src/components/chat/)
- **Search.** Firestore vector search and keyword ranking help match both everyday descriptions and specific terms such as a scheme or agency name. [Search code](backend/functions/search/)
- **Catalogue maintenance.** When someone suggests a scheme, the catalogue processor extracts details from the provider's page. A volunteer reviews the draft before it goes live. A scheduled job checks for broken links and refreshes the search index. [Catalogue processor](backend/scheme-processor/) · [Data maintenance guide](docs/data-changes.md)

## Get started

### Run the frontend

Install Git and Node.js 24. Copy the clone URL from the **Code** menu on GitHub and use it in place of `YOUR_CLONE_URL`. Use a fork's URL if you plan to open a pull request. [Download Node.js](https://nodejs.org/)

```sh
git clone --branch stg YOUR_CLONE_URL schemes-sg
cd schemes-sg/frontend
npm ci
npm run dev -- --hostname 127.0.0.1
```

Open [localhost:3000](http://localhost:3000/) for frontend work. The app shell and fixture-based tests work without cloud credentials. Live chat and catalogue data require the development setup below.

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

## Project structure

| Directory | What you will find |
| --- | --- |
| [`frontend/`](frontend/) | Next.js pages, the chat interface, the catalogue, and browser tests. |
| [`backend/functions/`](backend/functions/) | Python Firebase Functions for chat, search, feedback, and scheduled jobs. The chat agent uses Azure OpenAI and LangGraph. |
| [`backend/scheme-processor/`](backend/scheme-processor/) | Cloud Run service that reads provider pages and extracts scheme details for review. |
| [`backend/scripts/`](backend/scripts/) | Scripts for maintaining scheme data and loading environment configuration. |
| [`docs/`](docs/) | Notes on verification, data changes, and architectural decisions. |

Merging into `stg` deploys the development environment. Maintainers promote `stg` to `main` to deploy production. [Development site](https://schemessg-v3-dev.web.app/) · [Production site](https://schemes.sg/) · [Configuration and secrets](backend/AGENTS.md#secrets)

## Contributing

- **Improve the app.** Search the issues for work on chat, search, accessibility, and translations. If you report a bug, include what you tried, what happened, and what you expected. [Open issues](https://github.com/bettersg/SchemesSG_v3/issues)
- **Help keep scheme information current.** Suggest a missing scheme with a link to its provider. For a correction, use the feedback link on the relevant scheme page. [Suggest a scheme](https://schemes.sg/contribute/)

For code changes, fork the repository with `stg` included, branch from `stg`, and open your pull request against `stg`. Describe what someone can now do and how you verified it. [Fork on GitHub](https://github.com/bettersg/SchemesSG_v3/fork) · [Pull request template](pull_request_template.md) · [Verification guide](docs/verification.md)

## Licence

Built by volunteers with better.sg and released under the MIT licence. [better.sg](https://better.sg/) · [MIT licence](LICENSE)
