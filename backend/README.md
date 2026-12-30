# Backend for SchemesSG V3

Backend services for the Singapore government schemes discovery platform.

## Quick Navigation
- [Architecture](#architecture)
- [Project Structure](#project-structure)
- [Getting Started](#getting-started)
- [API Endpoints](#api-endpoints)
- [scheme-processor (Cloud Run)](#scheme-processor-cloud-run)
- [New Scheme Flow](#new-scheme-flow)
- [Batch Jobs](#batch-jobs)
- [Scripts](#scripts)
- [Deployment](#deployment)
- [Firebase Projects](#firebase-projects)

## Architecture

The backend consists of two main components:

1. **Firebase Functions** (Python 3.10) - API endpoints, Slack handlers, Firestore triggers
2. **scheme-processor** (Cloud Run, Python 3.11) - Heavy processing: web scraping, LLM extraction

### Tech Stack
- **Database**: Firestore with native Vector Search
- **Search**: Firestore Vector Search (migrated from ChromaDB)
- **LLM**: Azure OpenAI for field extraction
- **Scraping**: crawl4ai (primary) + pydoll (Cloudflare bypass)
- **Admin Workflow**: Slack approval for new schemes

### New Scheme Submission Flow
```
User submits scheme (/contribute)
         │
         ▼
  Creates doc in schemeEntries
         │
         ▼
  Firestore trigger fires
         │
         ▼
  Calls scheme-processor (Cloud Run)
         │
         ▼
  Scrape → LLM Extract → Post to Slack
         │
         ▼
  Admin reviews in Slack modal
         │
         ▼
  Approve → Added to schemes collection
```

### Monthly Batch Job
- Checks all scheme links for validity
- Marks dead links as inactive
- Posts summary to Slack
- Reindexes embeddings into Firestore

## Project Structure

| Directory | Description |
|-----------|-------------|
| `functions/` | Firebase Functions (Python 3.10) - API endpoints, Firestore triggers, Slack handlers |
| `functions/batch_jobs/` | Scheduled jobs (monthly link check & embedding reindex) |
| `functions/new_scheme/` | Firestore trigger + Slack approval workflow for new submissions |
| `functions/scripts/` | Setup scripts (populate embeddings, test vector search) |
| `functions/.env` | Local development (uses local scheme-processor) |
| `functions/.env.dev` | Dev config for scripts and `scheme-processor/deploy.sh` (`schemessg-v3-dev`) |
| `functions/.env.prod` | Prod config for scripts and `scheme-processor/deploy.sh` (`schemessg`) |
| `scheme-processor/` | Cloud Run service (Python 3.11) - web scraping, LLM extraction |
| `scripts/` | Data management scripts - see [scripts/README.md](scripts/README.md) |
| `firestore.indexes.json` | Firestore indexes including vector search index |

### Directory Tree

```
backend/
├── functions/                   # Firebase Functions (Python 3.10)
│   ├── batch_jobs/              # Scheduled link check and reindex
│   ├── new_scheme/              # Firestore trigger + Slack approval
│   ├── scripts/                 # Setup scripts (embeddings, testing)
│   ├── .env                     # Dev credentials (schemessg-v3-dev)
│   ├── .env.prod                # Prod credentials (schemessg)
│   └── main.py                  # Functions entry point
├── scheme-processor/            # Cloud Run service (Python 3.11)
│   ├── app/                     # FastAPI application
│   ├── deploy.sh                # Deployment script (--dev/--prod)
│   └── Dockerfile
├── scripts/                     # Data management scripts
│   └── README.md                # Detailed script documentation
├── firestore.indexes.json       # Vector search index config
└── docker-compose-firebase.yml  # Local development
```

## Getting Started

### Prerequisites
- Docker
- uv (Python package manager): `curl -LsSf https://astral.sh/uv/install.sh | sh`

### Environment Setup

1. Fill in config and secrets from Secret Manager with your own gcloud login.
   Ask a maintainer for dev access.
   ```bash
   gcloud auth login
   uv run python scripts/pull_secrets.py dev --docker
   ```
   The script writes `functions/.env`, `../frontend/.env.local`, and the
   ignored `functions/creds.json` used by Docker. It refreshes
   `functions/.env.dev` when present. Run it again after a config change or
   credential rotation. Access requires membership in
   [schemessg-dev@better.sg](https://groups.google.com/a/better.sg/g/schemessg-dev)
   and permission to list secrets in the dev project.

### Backend Development Compose

Keep and use `backend/docker-compose-firebase.yml` for backend-only work. It runs the local Firebase Functions emulator plus the real `scheme-processor` container with hot reload. This is the right runtime for Functions, triggers, scraping, Slack, and new-scheme pipeline development.

```bash
# From backend/: start Functions + scheme-processor
docker compose -f docker-compose-firebase.yml up --build

# Functions: http://localhost:5001
# Emulator UI / Functions inspector: http://localhost:4000
# scheme-processor: http://localhost:8081

docker compose -f docker-compose-firebase.yml logs -f
docker compose -f docker-compose-firebase.yml down
```

This is a **credentialed development stack**. It mounts `functions/.env` and `functions/creds.json` and, by default, local Functions access the shared `schemessg-v3-dev` Firestore because the Firestore emulator does not support the vector-search behavior used by scheme discovery. The UI at port 4000 inspects local emulated Functions; it does not display cloud Firestore documents.

For a cross-boundary acceptance check, run `./scripts/smoke-dev-search.sh` from the repository root instead. That root stack health-checks `scheme-processor`, Functions, and the frontend in dependency order, then uses Playwright to require real results from `schemessg-v3-dev`. It proves the processor's non-mutating `/health` endpoint but does not call `/process`, avoiding scraping, LLM calls, Firestore writes, and Slack side effects. See `../docs/smoke-testing.md`.

### Development Data

Normal local development and search smoke use the shared development dataset. Do not connect these workflows to production. Production export/import is an exceptional, maintainer-approved data operation—not a prerequisite for local development. The environment and representative-data strategy is tracked in #393.

### Running Tests

From `backend/` (canonical config in `pyproject.toml`):
```bash
uv run --frozen pytest                              # Secretless suite with coverage
uv run --frozen coverage json -o - | uv run --frozen python scripts/check_coverage.py
uv run --frozen pytest -m unit --no-cov             # Unit tier
uv run --frozen pytest -m "integration and not smoke" --no-cov
uv run --frozen pytest -m smoke --no-cov            # Opt-in, non-production only
```

See [tests/README.md](tests/README.md) for tier definitions and the current
coverage/runtime baseline.

## API Endpoints

Base URL (local): `http://127.0.0.1:5001/schemessg-v3-dev/asia-southeast1`

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Health check |
| `/schemes/{id}` | GET | Get scheme by ID |
| `/schemes/{id}/similar` | GET | IDs of schemes similar enough to stand in for this one, best match first. Few or none when few are |
| `/chat_message` | POST | Chat interface for recommendations |
| `/update_scheme` | POST | Submit new scheme or request edit |
| `/feedback` | POST | Submit user feedback |
| `/retrieve_search_queries/{session_id}` | GET | Get search history |
| `/whats_new` | GET | Public: app updates, and schemes added in the last 30 days dated by the reindex that made them searchable |
| `/slack_trigger_message` | POST | Trigger Slack review message |
| `/slack_interactive` | POST | Handle Slack buttons/modals |
| `/keep_endpoints_warm-0` | GET | Warmup function (scheduled) |

### Warmup Requests
All endpoints support warmup to reduce cold starts:
- **GET**: Add `?is_warmup=true`
- **POST**: Include `{"is_warmup": true}` in body

## scheme-processor (Cloud Run)

Separate service for heavy processing tasks.

### Endpoints
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Health check |
| `/process` | POST | Process new scheme submission |

### Dual Crawler Strategy
1. **crawl4ai** (Primary): BFS deep crawl
   - `max_depth=1`: Crawls 1 level deep
   - `max_pages=5`: Max 5 pages per scheme
   - Aggregates content from multiple pages

2. **pydoll** (Fallback): Cloudflare bypass
   - Headless Chrome with Xvfb virtual display
   - Used when crawl4ai fails on protected sites

### Research Agent
After the crawl, one agent fills in the listing, so the Slack form opens with researched values. It is a single LangGraph
loop, built with LangChain's `create_agent` (`app/services/research_agent.py`):

```
model -> tools -> model -> ... -> submit_draft -> checks -> done, or back to the model with the problems
```

**Skill.** The research rules are a skill in the standard format: `app/skills/scheme-research/SKILL.md`, with reference files
for documents, closed rounds, citations and examples. `SKILL.md` is always loaded; the agent opens a reference file when it needs one.
Change the rules there. The maintainers' own research skill should read the same files, not a copy.

**Tools.** `read_page` (web pages, FormSG forms, and PDFs with search inside them), `web_search` (Exa),
`find_listed_schemes`, `submit_draft`, `revise_draft` and `read_skill_file`. It can't write anything. `read_page` also says
where a page names the scheme, including in drop-downs, collapsed sections and page data.

**Hooks** (`research_hooks.py`) are LangChain middleware. They run on every turn or draft, so the model can't skip them:

| When | Hook | What it does |
|---|---|---|
| Each turn | `Limits` | Stops when the draft is done or after 14 turns. Near the end, only submitting is allowed |
| Each turn | `Skill` | Gives the model the rules |
| Each draft, 1st | `CodeChecks` | Fields, contacts, links, planning area, copied steps, and a real quote for every rule and step |
| Each draft, 2nd | `SecondReader` | Another model call compares each line with its page |
| Each draft, 3rd | `Verdict` | "Accepted", or the problems to fix. Ends the loop after three tries |

The checks themselves are in `research_checks.py` and `fact_check.py`:

- **Eligibility and how to apply**: every line needs an exact quote from a page it opened, with every number in that quote.
  The page must be about this exact scheme, or be a general page or form that names it. The second reader checks whose rule
  it is and that each step suits the people who can apply. A partly right line gets a corrected wording, which must pass the
  same check. A line that still fails is removed, and the card says why. Amounts in the description need the same proof.
- **Older sources**: a line needs a date only when no current page or latest edition says it. If something newer
  disagrees, the newer source wins.
- **Pages that disagree**: the second reader always sees the listing's own page, and writes down what any other page says
  instead. On who a provider takes, its own page beats a general page about the programme, even a ministry's. If a rule stays
  and another page disagrees, the card says so.
- **No exact match**: the listing says who to ask ("Contact ... to ask how to apply."). It never says that a provider
  doesn't publish something. The card gives the reviewer the gap.
- **Contacts and links**: phones, emails, the postal code and links must be on a page it opened, and links must work. A
  government form that is closed doesn't count. The email field and the Enquiries line are for the provider's own contacts:
  the agent is asked about another organisation's email, and the card says so if it stays. The address must give one of the site's 55 planning areas.
- **Paused schemes**: when a page has a notice such as "temporarily suspended", the agent is asked whether it is about this
  scheme. If so, the description, summary and how to apply start with it and give no steps, and the card has a warning at the
  top. If the draft says that the scheme is running, the card shows the notice. This is on the card only; #589 adds the field.
- **Tables**: `web_reader.py` writes each table as rows, with merged cells repeated, so a tick keeps its row and column.
- **Several ways to apply or kinds of applicant**: each has its own labelled bullet, and how to apply may then have 200 words
  instead of 110. The second reader walks one person of each kind through each way.
- **Closed rounds**: it asks about closing dates that have passed, and about a page with dates that wasn't opened.
- **Citations** (`citations.py`): a rule or step quoted from any page but the listing's own gets a small numbered link to its
  source, such as `[1](https://.../facts.pdf#page=2 "Fact sheet (2022), page 2")`. Code adds them from the checked proof, so
  the model can't invent one. The card lists these sources.
- **Needs review**: the card says so when there is no planning area, when eligibility or how to apply could not be
  confirmed, when a line about closed applications was removed, when web search didn't work, or when the fallback was used.

**Limits and failures**

- Up to 200 seconds. If time runs out during a check, the last checked draft is used.
- It opens public web addresses only. It can't read scanned PDFs, and it leaves fee tables out.
- If it returns no draft, the pipeline uses the single extraction call and regex contacts.
- If Azure finds text that tries to control the model, the entry goes to manual review with nothing filled in.
- `Exa search failed: 402` in the logs means that the Exa account has no credit left. Research goes on without web search.
- `EXA_API_KEY` is optional. Without it there is no web search, and sites that block us can't be read. Declare the secret in
  `bettersg/schemessg-infra`; `deploy.sh` adds it once it has a value.

### Local Testing
```bash
# Health check
curl http://localhost:8081/health

# Process a scheme (requires valid Firestore doc)
curl -X POST http://localhost:8081/process \
  -H "Content-Type: application/json" \
  -d '{"doc_id": "test", "scheme_name": "Test", "scheme_url": "https://example.com"}'
```

## New Scheme Flow

1. User submits scheme via `/contribute` page
2. Frontend calls `update_scheme` endpoint
3. Creates document in `schemeEntries` collection
4. Firestore trigger (`on_new_scheme_entry`) fires
5. Trigger calls scheme-processor Cloud Run service
6. scheme-processor:
   - Scrapes URL with crawl4ai/pydoll
   - Researches the scheme with a LangGraph agent: reads more pages, searches the web, looks for duplicates
   - Tags it with the taxonomy, and gets the planning area from OneMap API
   - If the agent returns no draft: one Azure OpenAI extraction call, plus contacts by regex
   - Updates Firestore with results
   - Posts to Slack for review
7. Admin reviews in Slack modal (can edit fields)
8. On approval: scheme added to `schemes` collection
9. On rejection: entry marked as rejected

## Batch Jobs

### scheduled_link_check_and_reindex
**Schedule**: Monthly (1st of month, 2am SGT)

**What it does**:
1. Checks all scheme links for HTTP 200
2. Marks dead links as `status: "inactive"`
3. Posts summary to Slack with dead links list
4. Regenerates embeddings for active schemes
5. Reindexes into Firestore Vector Search

**Manual trigger**:
```bash
cd backend/functions
uv run python -m scripts.run_link_check_and_reindex
```

### scheduled_whats_new_sync
**Schedule**: Daily (10am SGT), and right after every release: the `refresh-whats-new` job in
`.github/workflows/release.yml` runs it once the new release is in the feed.

**What it does**: reads the 10 latest GitHub releases from the repository's releases Atom feed,
and for each release not yet in Firestore `whatsNew/{tag}` has the LLM rewrite its notes into
plain-language entries in English, Chinese, Malay and Tamil. A release with nothing visitors would
notice is stored with no entries, so it is not sent again. The `/whats_new` endpoint serves the
stored entries to the frontend `/whats-new` page.

**Manual trigger**:
```bash
cd backend/functions
uv run python -c "from whats_new.whats_new import sync_whats_new_core; sync_whats_new_core()"
```

## Scripts

For detailed documentation on all scripts, see [scripts/README.md](scripts/README.md).

**Key scripts:**
| Script | Purpose |
|--------|---------|
| `functions/scripts/populate_embeddings.py` | One-time vector embeddings setup (requires `--dev` or `--prod`) |
| `functions/scripts/test_vector_search.py` | Test vector search queries |
| `scripts/download_prod_data.py` | Download production data for local development |

## Deployment

### Firebase Functions
Deployment is handled by GitHub Actions. **Do not use `firebase deploy` manually**.

### scheme-processor (Cloud Run)
```bash
cd backend/scheme-processor

# Deploy to development
./deploy.sh dev

# Deploy to production
./deploy.sh prod
```

The deploy script:
1. Builds container from source
2. Deploys to Cloud Run
3. Sets up IAM permissions for Firebase Functions to call it

## Firebase Projects

**Important**: Two separate Firebase projects exist.

| Environment | Project ID | Purpose |
|-------------|------------|---------|
| Production | `schemessg` | Live data, real users |
| Development | `schemessg-v3-dev` | Testing, emulator |

### Credential Files
- `functions/.env` - Local development (uses local scheme-processor)
- `functions/.env.dev` - Dev config for scripts and `scheme-processor/deploy.sh`. Create the file and run `scripts/pull_secrets.py dev` to populate it.
- `functions/.env.prod` - Prod config for scripts and `scheme-processor/deploy.sh`; secrets via `scripts/pull_secrets.py prod` (project owners only)
- `functions/creds.json` - Dev service account credential generated by the config pull with `--docker`
- `functions/creds.prod.json` - Prod service account

> **Important**: Scripts like `populate_embeddings.py` and `deploy.sh` require explicit environment flags (`--dev` or `--prod`) to prevent accidental operations on the wrong project.

**Never mix credentials between environments.**

## Security Notes

### Gitignored Files (Never Commit)
- `functions/.env`, `functions/.env.prod`
- `functions/creds.json`, `functions/creds.prod.json`
- `functions/google_sheets_credentials.json`
- `prod_schemes_data.json`
- `firestore-backup/`

### Environment Variables
Deployed Functions get config from their project's `SCHEMES_APP_CONFIG` entry
in Secret Manager. See Secrets in `backend/AGENTS.md` and
`functions/.env.example` for the local settings.
- Firebase Admin SDK credentials (`FB_*`)
- Azure OpenAI credentials
- Slack tokens (bot token, signing secret)

## Troubleshooting

### Backend Development Compose Issues

```bash
# From backend/
docker compose -f docker-compose-firebase.yml ps
docker compose -f docker-compose-firebase.yml logs backend scheme-processor
docker compose -f docker-compose-firebase.yml down
docker compose -f docker-compose-firebase.yml up --build
```

Use `down -v` only when you intentionally want to delete Compose-managed local volumes. It does not reset the shared cloud development database.

### Emulator UI Shows No Firestore Data

Expected: `start.sh` launches the Functions emulator only. Search uses cloud Firestore in `schemessg-v3-dev` for vector-search parity, so cloud documents do not appear in the local Emulator UI. Verify the configured project before investigating data:

```bash
grep '^FB_PROJECT_ID=schemessg-v3-dev$' functions/.env
```

### scheme-processor Connection Issues

- Confirm the `scheme-processor` service is healthy in the backend Compose logs.
- Confirm `PROCESSOR_SERVICE_URL=http://scheme-processor:8081` inside the backend container.
- The root development-search smoke includes `scheme-processor` and checks `/health`; it intentionally does not call the mutating `/process` pipeline.
