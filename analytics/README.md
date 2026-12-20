# Schemes.sg usage analytics

Local dashboard and pipeline for the yearly usage analysis (search, chat, GA4).
Not part of the app build or CI. **No data lives in this folder.**

## Data rules

- Exports hold free-text queries. Keep them in `~/schemes-analytics-data/` (outside the
  repo); the exporter refuses to write inside it.
- The dashboard runs locally only. It shows aggregates, never query or chat text.
- Public mode hides counts under 10. Use it for anything shared outside the team.

## Run

```bash
cd analytics
uv sync

# 1. Export Firestore (read-only). Needs a service-account key with Firestore read.
uv run --extra export python -m schemes_analytics.export --creds ../prod-creds.json

# 2. GA4: save report CSV exports into ~/schemes-analytics-data/ga/
#    The Reach tab reads these names (columns as in the 2026 pull):
#      channel_month.csv           Year month, Channel, Sessions, Total users, Engaged sessions
#      channel_landing_month.csv   Year month, Channel, Landing group, Sessions
#      scheme_landing_distinct.csv Year month, Distinct scheme pages landed on
#    Landing groups: scheme page, catalog, home, contribute, feedback, info pages, other.
#    Group page paths before saving; never save raw URLs (query strings can hold user input).
#    Any other GA CSV still shows in the GA explorer tab.

# 3. Labels (agent): list what still needs labels, then label with prompts/labels.md
uv run python -m schemes_analytics.labels todo --task needs

# 4. Dashboard
uv run streamlit run app.py
```

January full-year re-run: repeat steps 1 to 4. Labels are cached by text hash, so only
new texts need labelling. Edit `config/events.csv` for new outreach and releases.

## Layout

| Path | What |
|---|---|
| `schemes_analytics/export.py` | Firestore to CSV |
| `schemes_analytics/pipeline.py` | Cleaning, funnel, sessions |
| `schemes_analytics/labels.py` | Label batches and cache |
| `schemes_analytics/ga.py` | GA4 CSV reader |
| `app.py` | Streamlit dashboard |
| `config/` | Events, exclusions, place terms |
| `prompts/labels.md` | Labelling prompts |
| `METHOD.md` | Method and caveats (also in the dashboard) |
