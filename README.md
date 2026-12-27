# SchemesSG

SchemesSG helps people in Singapore find government and community assistance. Describe your situation in your own words, explore relevant schemes, and see eligibility and application steps with links to the source.

[Try the app](https://schemes.sg) · [Get started](#get-started) · [Contribute](#contributing)

![SchemesSG mobile demo showing chat and scheme results beside a walkthrough of a scheme’s eligibility and application details](docs/images/schemes-demo.gif)

_App footage from the volunteer team’s presentation._ [How we run Schemes.sg with Notion](https://www.tracilzw.com/decks/how-we-run-schemes-sg-with-notion.bento.html)

## Contributing

- **Improve the app.** Browse issues about search, accessibility, translations, and the catalogue. For a bug report, include what you tried and what you expected. [Open issues](https://github.com/bettersg/SchemesSG_v3/issues)
- **Add to the catalogue.** Know a missing assistance scheme? Share a link from the agency or provider. [Suggest a scheme](https://schemes.sg/contribute)

To contribute code, fork the repository with the `stg` branch included. Base your change on `stg` and open your pull request against `stg`. Describe what changed and how you tested it. [Fork on GitHub](https://github.com/bettersg/SchemesSG_v3/fork) · [Verification guide](docs/verification.md)

## Get started

Install Node.js 24 and clone your fork. Use the clone URL under **Code** on GitHub. [Download Node.js](https://nodejs.org/)

```sh
git clone --branch stg YOUR_FORK_URL schemes-sg
cd schemes-sg/frontend
npm ci
npm run dev -- --hostname 127.0.0.1
```

Open [localhost:3000](http://localhost:3000/) to work on the frontend. For live search, follow the development setup below.

### Run tests

Run the frontend unit and integration tests from `frontend/` with `npm test`. To run the backend suite, install uv and use these commands from the repository root. Both suites use test fixtures and run without cloud credentials. [Install uv](https://docs.astral.sh/uv/getting-started/installation/) · [Test commands](docs/verification.md)

```sh
cd backend
uv sync --locked
uv run --frozen pytest
```

### Try live development search

Use Docker Compose and a gcloud login with access to the development project. Get the development Firebase service account file `backend/functions/creds.json` from a maintainer. In your primary checkout, load the dev config and credentials from Google Cloud Secret Manager. Keep the generated env files and credentials in that checkout. [Development smoke guide](docs/smoke-testing.md)

```sh
(cd backend && uv run python scripts/pull_secrets.py dev)
```

In the checkout you’re testing, run `npm ci` and `npm run test:e2e:install` from `frontend/` to install the dependencies and Chromium. Then run the search smoke from the repository root. It starts the app stack and checks that a search returns real development results.

```sh
./scripts/smoke-dev-search.sh
```

For work on Functions, scraping, triggers, or Slack, use the backend Compose stack with hot reload. [Backend setup](backend/README.md)

```sh
cd backend
docker compose -f docker-compose-firebase.yml up --build
```

## Project structure

| Directory | What you’ll find |
| --- | --- |
| `frontend/` | Next.js app and browser tests. [Frontend guide](frontend/README.md) |
| `backend/functions/` | Firebase Functions for search, chat, and scheduled jobs. [Backend guide](backend/README.md) |
| `backend/scheme-processor/` | Cloud Run service for scraping and extracting scheme data. [Backend guide](backend/README.md) |
| `backend/scripts/` | Data and maintenance tools. [Scripts guide](backend/scripts/README.md) |

Search combines keyword matching and Firestore vector search. The chat assistant uses Azure OpenAI to help people narrow their options. [Product overview](PRODUCT.md) · [Design notes](DESIGN.md)

## Environments and maintenance

Merging into `stg` deploys the development environment. Maintainers promote `stg` to `main` to deploy production. [Staging](https://schemessg-v3-dev.web.app/) · [Production](https://schemes.sg)

The scheduled link check deactivates broken listings and refreshes search embeddings. [Scheduled job](backend/functions/batch_jobs/run_link_check_and_reindex.py) · [Data changes guide](docs/data-changes.md)

## Licence

Built by volunteers with better.sg and released under the MIT licence. [better.sg](https://better.sg) · [MIT licence](LICENSE)
