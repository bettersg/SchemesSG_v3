# Schemes.sg usage analytics

Local dashboard and pipeline for the yearly usage analysis (search, chat, GA4).
Not part of the app build or CI. **No data lives in this folder.**

## Data rules

- Exports hold free-text queries. Keep them in `~/schemes-analytics-data/` (outside the
  repo); the exporter refuses to write inside it.
- The dashboard runs locally only: `.streamlit/config.toml` binds it to 127.0.0.1, and the app
  refuses to load on any other address. Start it from `analytics/`. It shows aggregates, never
  query or chat text.
- Public mode blanks counts from 1 to 9, the percentages that rest on them, and the next
  smallest count where a total would give a blanked one back. Use it for anything shared
  outside the team. Limits: zeros and catalogue counts (schemes per type) stay visible, and it
  does not protect against someone combining several tables, so look over what you share.

## Latest data

The latest exports, GA4 tables and labels are in the Schemes Google Drive:
**Schemes files / Data Analysis / 2026 schemes-analytics-data**. Access is limited to the
Schemes team; the folder holds free-text queries, so do not share it further.

To use it, download the folder to `~/schemes-analytics-data/` (or point the dashboard's
"Data folder" box at wherever you put it). Expected layout:

| Folder | What |
|---|---|
| `raw/` | `searches.csv`, `recommendations.csv`, `chats.csv`, `schemes.csv` from the exporter |
| `ga/` | GA4 tables (see step 2 below) |
| `labels/` | Agent labels per task (`<task>.csv` or `<task>.<part>.csv`, columns `hash,label`) |

With that folder in place, skip steps 1 to 3 and run the dashboard (step 4).

## Run

```bash
cd analytics
uv sync --locked

# 1. Export Firestore (read-only). Needs a service-account key with Firestore read.
uv run --extra export python -m schemes_analytics.export --creds ../prod-creds.json

# 2. GA4: a browser agent pulls the tables from a signed-in Chrome page.
#    Follow prompts/ga_pull.md (Chrome DevTools tools; the person signs in, the agent
#    only reads reports). It writes 11 CSVs into ~/schemes-analytics-data/ga/.
#    The Reach tab reads these names (columns as in the 2026 pull):
#      channel_month.csv           Year month, Channel, Sessions, Total users, Engaged sessions
#      channel_landing_month.csv   Year month, Channel, Landing group, Sessions
#      scheme_landing_distinct.csv Year month, Distinct scheme pages landed on
#    Landing groups: scheme page, catalog, home, contribute, feedback, info pages, other.
#    Group page paths before saving; never save raw URLs (query strings can hold user input).
#    Any other GA CSV still shows in the GA explorer tab.

# 3. Labels (agents): export batches, label them with background agents as
#    prompts/labels.md ("Running the agents") describes, then check each part file.
uv run python -m schemes_analytics.labels todo --task needs --batch 300
uv run python -m schemes_analytics.labels check --task needs

# 4. Dashboard
uv run streamlit run app.py
```

Label tasks: `needs`, `chat_intent`, `unmet`, `agency_type`, `portal` (portal taxonomy for
demand vs supply). When several agents label in parallel, give each its own scratch folder
and output file (`<task>.p0.csv`, `<task>.p1.csv`, …): shared scratch files once attached
labels to the wrong texts. Run `labels check --task <task>` before using new labels.

January full-year re-run: repeat steps 1 to 4. Labels are cached by text hash, so only
new texts need labelling. Edit `config/events.csv` for new outreach and releases. Upload
the refreshed data folder to the Drive location above.

## Layout

| Path | What |
|---|---|
| `schemes_analytics/export.py` | Firestore to CSV |
| `schemes_analytics/pipeline.py` | Cleaning, funnel, sessions |
| `schemes_analytics/labels.py` | Label batches and cache |
| `schemes_analytics/ga.py` | GA4 CSV reader |
| `schemes_analytics/portal.py` | Demand vs supply and profile × scheme type |
| `schemes_analytics/privacy.py` | Public mode: hiding small counts |
| `app.py` | Streamlit dashboard |
| `config/` | Events, exclusions, place terms, portal taxonomy |
| `prompts/labels.md` | Labelling prompts, agent run steps, checks |
| `prompts/ga_pull.md` | GA4 pull steps for a browser agent |
| `METHOD.md` | Method and caveats (also in the dashboard) |
