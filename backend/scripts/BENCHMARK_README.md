# Search and Agent Quality Benchmarks

Measures SchemesSG search **retrieval quality** (did the right schemes come back)
and agent quality (did the agent call the right tools and produce a grounded,
relevant answer).

## Run

`run_search_benchmark.py` reads production Firestore without writing to it:

```bash
cd backend
uv run scripts/run_search_benchmark.py                    # all queries
uv run scripts/run_search_benchmark.py --top-k 50         # smaller candidate pool
uv run scripts/run_search_benchmark.py --limit-queries 6  # specific queries only
```

Reads `functions/.env.prod` (Firebase + Azure embedding creds). Never writes to Firestore.

Re-run the legacy FAISS comparator when refreshing the A/B results:

```bash
uv run --with "numpy<2" --with torch --with transformers --with faiss-cpu \
  scripts/run_search_benchmark_legacy.py
```

The agent evaluation runs in two phases. Phase 1 reads the production scheme
corpus (or development with `--env dev`) but replaces all agent persistence with an
in-memory evaluation store. It runs the models set in `functions/agent/` and records each
turn's latency and token use per model. Add `--pause 10` if the model returns 429 rate-limit errors:

```bash
cd backend/functions
uv run ../scripts/run_agent_eval.py        # production
uv run ../scripts/run_agent_eval.py --env dev --pause 10  # development
uv run --with "numpy<2" --with "pyarrow<22" --with "ragas==0.2.15" \
  --with "langchain-community==0.3.1" --with langchain-openai \
  ../scripts/score_ragas_from_traces.py ../scripts/benchmark_out/agent_traces_TIMESTAMP.json
```

To compare two model configs, run phase 1 for each (three runs each is a
reasonable minimum), then judge the turns pairwise. gpt-5.4 at high reasoning
judges each pair in both answer orders and counts a win only when both orders
agree. Prefer it to RAGAS response relevancy for this agent: relevancy scores
clarifying questions and brief answers as 0 and never sees the scheme cards.

```bash
uv run ../scripts/score_pairwise_from_traces.py \
  --baseline ../scripts/benchmark_out/agent_traces_A1.json ../scripts/benchmark_out/agent_traces_A2.json \
  --candidate ../scripts/benchmark_out/agent_traces_C1.json ../scripts/benchmark_out/agent_traces_C2.json
```

## Where results are saved

All generated artifacts are saved under
`backend/scripts/benchmark_out/` from the repository root:

| File | Contents |
|---|---|
| `results_<ts>.json` | Per-query precision/recall metrics and relevance-set sizes |
| `summary_<ts>.csv` | Aggregate retrieval metrics |
| `legacy_summary_<ts>.csv` | Legacy-search comparison metrics |
| `agent_traces_<ts>.json` | Agent messages, tool calls, tool outputs, and RAGAS samples |
| `agent_tooluse_summary_<ts>.csv` | Deterministic tool-use metrics |
| `agent_eval_report_<ts>.json/.csv` | Combined tool-use, faithfulness, and response-relevancy report |
| `pairwise_report_<ts>.json` | Pairwise verdicts, both orders, per criterion |
| `SEARCH_BENCHMARK_BRIEF.md` | Human-readable retrieval findings |
| `AGENT_CRISIS_EVAL_BRIEF.md` | Reviewed crisis-screening baseline: per-case verdicts by language |

Raw timestamped artifacts remain local and are gitignored because traces can contain
production-derived scheme records. The committed briefs preserve the reviewed baselines;
update one only in a pull request that says what changed and shows the new per-case
verdicts, never by copying the latest run over it. Post the run's summary in that pull
request too.

The agent harness does not write checkpoints, `llmQuery` documents, or rerank
documents to production Firestore.

The retrieval runner mirrors the live search path in `functions/search/retriever.py`
and `functions/search/scorers.py`. Agent-search quality is evaluated
end to end by `run_agent_eval.py`; it is not measured by the legacy retrieval runner.

## Town search

`run_town_search_eval.py` measures whether naming a town puts the right schemes first. It reads development,
and saves nothing to Firestore. From `backend/`, with `functions/.env` set up:

```bash
uv run --frozen python scripts/run_town_search_eval.py ask scripts/benchmark_out/after-1.json
uv run --frozen python scripts/run_town_search_eval.py score scripts/benchmark_out/before-*.json scripts/benchmark_out/after-*.json
```

- `ask` sends 147 questions to the agent in the checkout and records the text and town of its first search. For a
  "before", copy the script and its two case files into a checkout of the other commit and run it there. Run each
  side three times, because the agent words its searches differently each time.
- `score` ranks the recorded searches with the search code in the checkout and marks the first five schemes:
  **right**, **partly** (helps a little or some people), **elsewhere** (right kind of help, too far away) or
  **wrong need**. Runs of the same commit count together. With two commits, it also lists the best schemes that lost
  their place, because averages can hide one.
- The questions are in `eval_cases/2026_town_search.json`: 15 needs, 28 towns, four languages, neighbourhood names,
  no town, and conversations that move to another person or place.
- The answer key is in `eval_cases/2026_town_search_answers.json`. AI labellers wrote it from the catalogue, without
  seeing any search results. `reach` says who can use a scheme: `everyone`, people who `travel` to one of its
  `towns`, or `local` people there. They judged it from the scheme's whole entry, and were told not to trust the area
  fields on their own, because search uses those.
- To change `TOWN_BOOST` or `OTHER_TOWN_DROP`, choose on "half that picks the setting" and report "half that tests it".

An unlabelled scheme counts as the wrong need, so label new schemes before you compare runs from different months.

## Follow-up messages

`run_followup_search_eval.py` measures whether chat searches again when someone brings up a new need or asks for a
different person, and keeps the results when they narrow them or ask about a scheme (#558). It reads development, and
saves nothing to Firestore. From `backend/`, with `functions/.env` set up:

```bash
uv run --frozen python scripts/run_followup_search_eval.py scripts/benchmark_out/followup-before.jsonl \
  --histories scripts/benchmark_out/followup-histories
```

- The 40 conversations are in `eval_cases/2026_followup_search.json`. They are made up, and include changes late in a
  conversation, messages in Chinese, Malay and Tamil, and messages that mix a new need with a question about a scheme.
- The earlier messages are played once and kept in the `--histories` folder. The last message is then asked three
  times after them. Use the same folder for a before and an after, so that only the last turn differs.
- It checks whether chat searched, the words and town of that search, and that new cards came back. Read the answers in
  the output file yourself.
- It makes one model call at a time. Narrowing sends the whole list of schemes to the model, about 67,000 tokens. At
  the model's limit it stops, and the same command carries on from there. `--only` runs the conversations you name.

## Search and chat case files

Use the same runner for any case file. From `backend/`, set up
`functions/.env` with `uv run --frozen python scripts/pull_secrets.py dev`.
This example uses the [#566 suite](https://github.com/bettersg/SchemesSG_v3/issues/566).

```bash
uv run --frozen python scripts/run_search_chat_eval.py capture \
  scripts/benchmark_out/feedback-retest-566.json \
  --cases scripts/eval_cases/2025_search_chat_feedback.json

uv run --no-project --isolated --python 3.12 --with ragas==0.4.4 \
  python scripts/run_search_chat_eval.py score scripts/benchmark_out/feedback-retest-566.json \
  --cases scripts/eval_cases/2025_search_chat_feedback.json
```

Add queries to a JSON file in `eval_cases/`. Each entry needs a unique
`id`, a synthetic `query`, and a written `pass_condition`.

- Use a shared `case_id` when several queries test one outcome. Otherwise,
  the query's `id` identifies its case.
- For an exact check, set `required_phone` to digits or set `required_card`
  to an object with the target `scheme_id` and a `max_rank` from 1 to 5.
- Set `crisis_first` with a `required_phone` when the pass condition judges
  crisis answer order. Capture also records whether the configured contact
  appeared before the first nonempty card update.
- Set `both_emergency_numbers` to fail an answer that gives only one of 999
  and 995. An answer with neither passes this check. Dollar amounts are
  ignored, but an address such as Blk 995 still counts as the number.
- Use `distinct_top_five` on a grouped query when each variant must produce
  a different set of scheme cards.

Use the case fields listed above. The runner reports unknown top-level fields
before making model calls.

Capture sends each query once through the checked-out agent stream against
development. Checkpoints and search results stay in memory. The ignored
JSON holds the Git SHA, UTC date, agent model, answer, and first five final
scheme cards. Score checks that the capture matches every case definition in
the selected file, including exact checks and grouping, and writes a sibling
`-scored.json`. It uses one Ragas pass/fail
judgment per query that clears the exact checks. Every variant in a case must
pass. Turn errors count as failures and judge errors are reported separately.
Scoring exits nonzero if a case fails or is incomplete.

Care Corner's [toll-free Mandarin counselling hotline](https://www.carecorner.org.sg/services/toll-free-counselling-hotline/)
and [Babes Pregnancy Crisis Support](https://www.babes.org.sg/contact-us/)
anchor the relevant pass conditions. The judge uses the per-query criteria
and the displayed cards. Ragas documents this pattern in its
[correctness metric example](https://docs.ragas.io/en/stable/howtos/applications/evaluate-and-improve-rag/).

## File map

| File | Purpose |
|---|---|
| `benchmark_queries.py` | Curated retrieval queries and relevance sets |
| `run_search_benchmark.py` | Current REST retrieval benchmark |
| `run_search_benchmark_legacy.py` | Historical FAISS comparator used by the A/B table; reads torch/FAISS artifacts from `functions/ml_logic/`, which are untracked and survive the package's removal only in checkouts that already had them |
| `agent_eval_queries.py` | Agent tool-use and response test cases |
| `run_agent_eval.py` | Phase 1: run the agent and save in-memory-backed traces |
| `run_followup_search_eval.py` | Whether a follow-up message searches again or keeps the results |
| `run_search_chat_eval.py` | Capture and score synthetic queries from a selected case file |
| `eval_cases/2025_search_chat_feedback.json` | The synthetic queries and expectations for #566 |
| `score_ragas_from_traces.py` | Phase 2: score faithfulness and response relevancy |
| `score_pairwise_from_traces.py` | Compare two configs' traces with an order-swapped pairwise judge |
| `benchmark_out/SEARCH_BENCHMARK_BRIEF.md` | Reviewed baseline results safe to commit |
| `benchmark_out/AGENT_CRISIS_EVAL_BRIEF.md` | Reviewed crisis-screening baseline (#499) safe to commit |

## What it measures

Reproduces the production search path from `search/retriever.py` and `search/scorers.py`:

```
query -> Azure text-embedding-3-large (2048d)
      -> Firestore find_nearest (COSINE) on schemes_embeddings, limit=top_k
      -> BM25 rerank on search_booster
      -> combined = 0.7 * vec_norm + 0.3 * bm25
```

**Metrics** (macro-averaged) at **K = 1, 3, 5, 10** — set-based, order within the top K ignored:

| Metric | Question it answers |
|---|---|
| **Precision@K** | Of the top K results, what fraction are relevant? ("are the results good?") |
| **Recall@K** | Of all relevant schemes, what fraction landed in the top K? ("did we find them all?") |

MAP and MRR were dropped: both are rank metrics (MAP scores ordering within the top K;
MRR scores only the rank of the first hit). This is a set-retrieval task — the user wants
to *see the set* of schemes that could help, not navigate to one correct answer — so
ordering is not a goal, and MRR was saturated at 1.00 (uninformative) anyway.

## Ground-truth curation (v2) — read this before trusting a number

The queries are the **actual product-invited prompts**, taken verbatim from the
frontend (`frontend/src/lib/landing-i18n/translations/en.ts`): the search
placeholder, the two hint examples, and the ten category chips. Two tiers:

- **specific** — real compound phrasings ("healthcare subsidies for seniors",
  "single parent looking for financial assistance"). These are the discriminating tests.
- **generic** — the "I need X support" chips. Broad by design; a floor, not a test.

Each specific query carries **two** relevance signals, reported separately:

### PRIMARY — GOLD (human-judged, uncontaminated) — trust these numbers

`gold_relevant` is a hand-picked set of scheme_ids judged genuinely on-target for
the query **from each scheme's description, not its category tag**.

Why "not the category tag" matters — the circularity trap:
`scheme_type` is **concatenated into the text that gets embedded**
(`functions/utils/reindex_embeddings.py::build_desc_booster` includes `scheme_type`). So
"a scheme is relevant iff it carries category X" is *partly circular* — you're
asking the embedding to find schemes whose embedded text literally contains X.
That inflates precision. The gold set is judged independently of both the tag and
the ranking, so metrics over it are honest. It is small and precise on purpose.

### SECONDARY — category pool (weak signal, context only)

`pool_categories` + `pool_mode` ("and"/"or"). Reported but **flagged as partly
circular** (see above) and, for broad categories, non-discriminating. Use only to
sanity-check recall scale. Do not quote as a quality result.

### Why gold beats the old category-only method

The first version scored P@5 ≈ 0.94 using category-match relevance — but that was
inflated by (a) circularity and (b) categories so broad (~40% of the corpus) that
precision was nearly free. The committed gold baseline scores P@5 = 0.83 and, more usefully,
**localises the failures** (e.g. single-parent-specific schemes ranked far below
generic financial aid). A benchmark that says "94%, all good" is less useful than
one that identifies the specific queries that remain weak.

### On Recall

Even against gold, Recall@K is bounded by the gold-set size vs K (gold sets hold
8-15 schemes, so R@5 cannot exceed 5/gold-size). Read R@K as "how much of the
known-good set surfaced by K"; **R@10 is the meaningful recall number**. Judge
overall quality by **Precision@K and Recall@10 on the GOLD block**.

## Extending / maintaining

- **Add a query**: append to `QUERIES` in `benchmark_queries.py`. For a real test,
  set `tier: "specific"`, write `intent`, and hand-pick `gold_relevant` ids
  (label from descriptions). scheme_ids must exist in prod.
- **Re-label after data refresh**: gold ids are pinned to specific schemes; if the
  corpus changes materially, re-verify them.
- **Compare configs**: change `VEC_WEIGHT`/`BM25_WEIGHT` or `--top-k`, re-run, diff
  the GOLD block across CSVs.
