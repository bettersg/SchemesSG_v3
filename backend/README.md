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

1. **Firebase Functions** (Python 3.10) - API endpoints, the Notion review job, Firestore triggers
2. **scheme-processor** (Cloud Run, Python 3.11) - Heavy processing: web scraping, LLM extraction

### Tech Stack
- **Database**: Firestore with native Vector Search
- **Search**: Firestore Vector Search (migrated from ChromaDB)
- **LLM**: Azure OpenAI for field extraction
- **Scraping**: crawl4ai (primary) + pydoll (Cloudflare bypass)
- **Admin Workflow**: every change to a scheme is approved on a Notion board; Slack only gets plain alerts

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
  Scrape → Research agent → Ready for review
         │
         ▼
  Hourly job adds a row to the Notion board
         │
         ▼
  Volunteer checks the row, sets Approved
         │
         ▼
  Hourly job saves it to the schemes collection
```

### Monthly Batch Job
- Checks all scheme links for validity
- Marks dead links as inactive
- Posts summary to Slack
- Reindexes embeddings into Firestore

## Project Structure

| Directory | Description |
|-----------|-------------|
| `functions/` | Firebase Functions (Python 3.10) - API endpoints, Firestore triggers, handlers of older Slack cards |
| `functions/batch_jobs/` | Scheduled jobs (link check & embedding reindex, Notion review board, review leaderboard) |
| `functions/new_scheme/` | Firestore trigger for submissions, and what an approval saves |
| `functions/scripts/` | Setup scripts (populate embeddings, test vector search) |
| `functions/.env` | Local development (uses local scheme-processor) |
| `functions/.env.dev` | Dev config for scripts (`schemessg-v3-dev`) |
| `functions/.env.prod` | Prod config for scripts (`schemessg`) |
| `scheme-processor/` | Cloud Run service (Python 3.11) - web scraping, LLM extraction |
| `scripts/` | Data management scripts - see [scripts/README.md](scripts/README.md) |
| `firestore.indexes.json` | Firestore indexes including vector search index |

### Directory Tree

```
backend/
├── functions/                   # Firebase Functions (Python 3.10)
│   ├── batch_jobs/              # Scheduled link check and reindex
│   ├── new_scheme/              # Firestore trigger + approvals
│   ├── scripts/                 # Setup scripts (embeddings, testing)
│   ├── .env                     # Dev credentials (schemessg-v3-dev)
│   ├── .env.prod                # Prod credentials (schemessg)
│   └── main.py                  # Functions entry point
├── scheme-processor/            # Cloud Run service (Python 3.11)
│   ├── app/                     # FastAPI application
│   ├── deploy.sh                # Deployment script (dev/prod), run by GitHub Actions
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
| `/slack_trigger_message` | POST | Trigger Slack review message (not used for reviews any more) |
| `/slack_interactive` | POST | Handle buttons and forms of review cards from before #637 |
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
After the crawl, one agent fills in the listing, so the review row holds researched values. It is a single LangGraph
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
  same check. A line that still fails is removed, and the row says why. Amounts in the description need the same proof.
- **Older sources**: a line needs a date only when no current page or latest edition says it. If something newer
  disagrees, the newer source wins.
- **Pages that disagree**: the second reader always sees the listing's own page, and writes down what any other page says
  instead. On who a provider takes, its own page beats a general page about the programme, even a ministry's. If a rule stays
  and another page disagrees, the row says so.
- **No exact match**: the listing says who to ask ("Contact ... to ask how to apply."). It never says that a provider
  doesn't publish something. The card gives the reviewer the gap.
- **Contacts and links**: phones, emails, the postal code and links must be on a page it opened, and links must work. A
  government form that is closed doesn't count. The email field and the Enquiries line are for the provider's own contacts:
  the agent is asked about another organisation's email, and the card says so if it stays. The address must give one of the site's 55 planning areas.
- **Paused schemes**: when a page has a notice such as "temporarily suspended", the agent is asked whether it is about this
  scheme. If so, the description, summary and how to apply start with it and give no steps, and the card has a warning at the
  top. If the draft says that the scheme is running, the card shows the notice. This is on the card only; #589 adds the field.
- **Tables**: `web_reader.py` writes each table as rows, with merged cells repeated, so a tick keeps its row and column.
- **Several centres**: `more_centres` holds all but the first, each checked and matched to its own planning area. An update keeps the live centres unless the draft says why not, and never brings back an address that the draft leaves out on purpose. The card and the form list every centre that approving saves
- **Several ways to apply or kinds of applicant**: each has its own labelled bullet, and how to apply may then have 200 words
  instead of 110. The second reader walks one person of each kind through each way.
- **Closed rounds**: it asks about closing dates that have passed, and about a page with dates that wasn't opened.
- **Citations** (`citations.py`): a rule, a step or a sentence of the description quoted from any page but the listing's own, child
  pages included, gets a small numbered link to its source, such as `[1](https://.../facts.pdf#page=2 "Fact sheet (2022), page 2")`. Code adds them from the checked proof, so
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
5. Trigger stops a scheme whose link and name are both listed already, and tells Slack. Otherwise it calls the scheme-processor Cloud Run
   service. A scheme that only shares its link gets a row that names the listings with that link
6. scheme-processor:
   - Scrapes URL with crawl4ai/pydoll
   - Researches the scheme with a LangGraph agent: reads more pages, searches the web, looks for duplicates
   - Tags it with the taxonomy, and gets the planning area from OneMap API
   - If the agent returns no draft: one Azure OpenAI extraction call, plus contacts by regex
   - Updates Firestore with results
   - Marks the entry `review_status: pending`
7. Within the hour, the entry gets a row on the Notion review board (below)

An update (`typeOfRequest: update`) takes the same path. A retirement skips the scheme-processor.

## Review board

Every change to a scheme is a row on the "Schemes waiting for review" board in Notion, whatever it came from:

| Type | Comes from | Approved | Rejected |
|---|---|---|---|
| Edit | the monthly content check (`contentChecks`), or an update that someone sent in (`schemeEntries`) | saves the fields that changed | the listing stays. For the monthly check, the same change isn't flagged again |
| New | a new scheme that someone sent in (`schemeEntries`) | adds the scheme | the entry is marked as rejected |
| Retire | a retirement request (`schemeEntries`) | takes the scheme off the site and out of search | the entry is marked as rejected |

`scheduled_notion_content_review` runs every hour: it adds rows for what waits, then saves rows that are Approved or Rejected and
removes them. The fields hold the agent's draft, with its sources; a folded table shows the live and the suggested text, and a box what the agent couldn't
confirm. A row goes back to "👉 Click to decide", with the reason, when saving it could lose something: a centre it can't read, or a field that
someone else changed since. Column names are a contract with the board: renaming one breaks the sync. Details are in
`functions/batch_jobs/notion_content_review.py`, and what an approval saves in `functions/new_scheme/approval_handler.py`.

Set by hand on the board, because Notion's API can't make rules:

- The formula field `↗️ Open website` is a link to the address in Link, which is text so that people can edit it.
- The formula field `🚦 Ready?` says what to do next: what to fix, or to set Status. It repeats the checks that send a row back, so people see them while they type.
- The rules (⚡) copy an edited scheme name between the page title and its field, put whoever edits a row in Reviewer, and set
  Status back to "👉 Click to decide" when someone approves a row whose `🚦 Ready?` shows ❌. Without them, the job still makes
  the same checks.

Cards that were posted to Slack before #637 can still be decided there.

### Monthly content check
A Cloud Run job (`scheme-processor/app/run_content_check.py`, 1st of the month) reads each scheme's page and compares it with the
one it saved last time, by hash. When the page is different in any way, the research agent drafts the whole listing, and every
field that differs from the live one goes on the row. Nothing decides first whether the change matters. These never make a row:

- a link that changed since the last check: its page is saved as the new starting point
- a "page not found" or maintenance page: it counts as a failed check, and is never saved
- a firewall or robot check: Exa reads the page instead. If it can't, that counts as a failed check too
- a contact that left the page but isn't on the listing
- a scheme that the agent gave no draft for: it is checked again at the end of the run, then reported as failed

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
GitHub Actions deploys it with `scheme-processor/deploy.sh`, in `.github/workflows/deploy_scheme_processor.yml`: to
`schemessg-v3-dev` on every push to `stg`, and to `schemessg` on every push to `main`, when `scheme-processor/` or its config
scripts change. Run the workflow again from the Actions tab to redeploy. A dev deploy takes about 5 minutes.

The script:
1. Reads the plain env vars from the project's `SCHEMES_APP_CONFIG` secret, never a local `.env` file, and attaches the
   secrets in `SECRETS` from Secret Manager.
2. Builds from source and starts a revision with no traffic, at the `candidate` tag URL.
3. Checks that revision: an unsigned call must get Cloud Run's 403, `/health` must answer, and `/health/model` must get an
   answer from the service's model and the content check's model. If a check fails, the deploy stops and traffic stays where it was.
4. Moves all traffic to that revision, then points the `scheme-content-check` job at the same image.

The last lines of the log give the rollback commands, with the revision and image that were live before. To roll back by
hand: `gcloud run services update-traffic scheme-processor --to-revisions <revision>=100` and
`gcloud run jobs update scheme-content-check --image <image>`, both with `--region asia-southeast1 --project <project>`.

To deploy by hand, with your own login (project owners for prod): `./deploy.sh dev` or `./deploy.sh prod` from
`backend/scheme-processor`. It never changes your gcloud default project.

#### One-time setup, per project

Each project needs this once, before its first deploy from GitHub Actions. The service and the job must exist first: a deploy with no traffic cannot create a service.

The deploy account, and the Workload Identity provider that lets only this workflow, on its branch, act as it. There is no key
to store. For production, use `P=schemessg N=995775173119 BRANCH=main`:

```sh
P=schemessg-v3-dev N=61669875427 BRANCH=stg
SA=scheme-processor-deployer@$P.iam.gserviceaccount.com
gcloud iam service-accounts create scheme-processor-deployer --project $P --display-name "Deploys scheme-processor from GitHub Actions"
for role in roles/run.sourceDeveloper roles/serviceusage.serviceUsageConsumer roles/secretmanager.viewer; do
  gcloud projects add-iam-policy-binding $P --condition None --member serviceAccount:$SA --role $role
done
gcloud iam service-accounts add-iam-policy-binding $N-compute@developer.gserviceaccount.com --project $P \
  --member serviceAccount:$SA --role roles/iam.serviceAccountUser
gcloud iam workload-identity-pools create github-actions --project $P --location global --display-name "GitHub Actions"
gcloud iam workload-identity-pools providers create-oidc schemessg-v3 --project $P --location global \
  --workload-identity-pool github-actions --issuer-uri https://token.actions.githubusercontent.com \
  --attribute-mapping "google.subject=assertion.sub,attribute.repository_id=assertion.repository_id" \
  --attribute-condition "assertion.repository_id == '812147991' && assertion.workflow_ref == 'bettersg/SchemesSG_v3/.github/workflows/deploy_scheme_processor.yml@refs/heads/$BRANCH'"
gcloud iam service-accounts add-iam-policy-binding $SA --project $P --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/projects/$N/locations/global/workloadIdentityPools/github-actions/attribute.repository_id/812147991"
```

The account also reads `SCHEMES_APP_CONFIG`: it is in that secret's accessors in `bettersg/schemessg-infra`.

The monthly schedule for the content check (1:00 SGT on the 1st), and the Firebase service account's right to call the
service and run the job. For production, `FIREBASE_SA=firebase-adminsdk-jt0tt@schemessg.iam.gserviceaccount.com`:

```sh
FIREBASE_SA=firebase-adminsdk-fehbb@schemessg-v3-dev.iam.gserviceaccount.com
gcloud run services add-iam-policy-binding scheme-processor --region asia-southeast1 --project $P \
  --member serviceAccount:$FIREBASE_SA --role roles/run.invoker
gcloud run jobs add-iam-policy-binding scheme-content-check --region asia-southeast1 --project $P \
  --member serviceAccount:$FIREBASE_SA --role roles/run.invoker
gcloud scheduler jobs create http scheduled-content-check --location asia-southeast1 --project $P \
  --schedule "0 1 1 * *" --time-zone Asia/Singapore --http-method POST --oauth-service-account-email $FIREBASE_SA \
  --uri "https://asia-southeast1-run.googleapis.com/v2/projects/$P/locations/asia-southeast1/jobs/scheme-content-check:run"
```

Only production reviews content. In development, the monthly schedule and the hourly Notion job are paused, because a run would use up
the AI model that live chat shares, and the code never touches Notion outside `schemessg`. To pause a schedule again:
`gcloud scheduler jobs pause scheduled-content-check --location asia-southeast1 --project schemessg-v3-dev`.

## Firebase Projects

**Important**: Two separate Firebase projects exist.

| Environment | Project ID | Purpose |
|-------------|------------|---------|
| Production | `schemessg` | Live data, real users |
| Development | `schemessg-v3-dev` | Testing, emulator |

### Credential Files
- `functions/.env` - Local development (uses local scheme-processor)
- `functions/.env.dev` - Dev config for scripts. Create the file and run `scripts/pull_secrets.py dev` to populate it.
- `functions/.env.prod` - Prod config for scripts; secrets via `scripts/pull_secrets.py prod` (project owners only). `scheme-processor/deploy.sh` reads neither file: it takes its config from Secret Manager.
- `functions/creds.json` - Dev service account credential generated by the config pull with `--docker`
- `functions/creds.prod.json` - Prod service account

> **Important**: Scripts like `populate_embeddings.py` and `deploy.sh` require an explicit environment (`--dev`/`--prod`, or `dev`/`prod` for `deploy.sh`) to prevent accidental operations on the wrong project.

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
