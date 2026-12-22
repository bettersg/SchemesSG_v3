## Method

**Sources.** Firestore `schemessg` (read-only export): `userQuery` (legacy searches),
`llmQuery` (searches run by the v4 agent), `chatHistory` (legacy `messages` schema to
Jun 2026, LangGraph checkpoint schema after), `schemes`. GA4 property 280588414 report
exports.

**Session.** One visit to the tool. Legacy era: a valid `userQuery` search, plus the
legacy chat with the same id as its follow-ups. v4 era (from 21 Jun 2026): a chat
session with at least one user message. Agent searches are not sessions.

**Cleaning (funnel tab).**
1. Synthetic bursts: days with more than 10x the trailing 28-day median and more than
   50 docs, inside a range listed in `config/exclusions.csv` (11 to 21 Jun 2026).
2. Repeats: the same normalised text within 10 minutes keeps the first copy.
3. Noise: under 3 characters, a stop list (hi, test, …) or no word of 2+ letters.

Unlike 2025, non-English queries are kept and counted (What they ask tab).

**Year over year.** May to December in both years, from one pipeline on one export.
Numbers differ from the 2025 Notion page, which used other filters.

**Labels.** Needs (NCSS Programme Taxonomy v1.1), chat intent (2025 three buckets),
weak-match themes and provider type are labelled by a Claude agent with
`prompts/labels.md`, cached by text hash outside the repo. Agreement against a 200-row
hand-labelled sample is reported when the gold file exists.

**Caveats.**
- No catalogue version on `userQuery`; the catalogue grew from ~480 to ~790 active.
- Similarity scores differ by era (legacy cosine vs v4 hybrid), so weak-match analysis
  uses legacy rows, bottom decile per year.
- GA4 custom events start 6 Oct 2026; outbound click tracking from Nov 2026.
- No partner API usage log exists (rate-limit counters expire after 10 minutes).
- One session per visit, not per person: there is no user id.
