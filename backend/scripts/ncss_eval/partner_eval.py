"""Partner-labelled eval set: score tags against a partner's review at NCSS-parent level.

A partner reviews programmes in NCSS parent labels (need, intervention, age group, profile), not Schemes SG terms,
and often asks for parents that no Schemes SG term rolls up to yet. Scoring at parent level measures what the
partner asked for; a vocabulary gap shows up as a false negative instead of being hidden.

Data never leaves data/ (gitignored): the review sheet, the transcribed edits and the gold name agencies.

usage:
  partner_eval.py import-sheet <xlsx> [--out data/partner_a_sheet.json]
      Rows of the review sheet -> JSON: programme, agency, the tags as reviewed (canonical terms), mapping outcome.
  partner_eval.py build-gold [--sheet ...] [--edits data/partner_a_edits.json] [--out data/partner_a_gold.json]
      Gold = parents of the as-reviewed tags, then the partner's add/remove edits. Validates every label.
  partner_eval.py split [--gold ...] [--seed 491] [--out data/partner_a_split.json]
      Fixed dev/test halves of the scored rows.
  partner_eval.py fetch --env-file <functions .env> --project <FB_PROJECT_ID>
      READ-ONLY. Row -> scheme id (data/partner_a_ids.json) and tagger input (data/partner_a_sample.jsonl).
      Names that differ from the catalogue: pin them in data/partner_a_ids_manual.json (row -> scheme id).
      Then: SAMPLE=data/partner_a_sample.jsonl RUN_TAG=-partner-a uv run python run_luna.py medium
  partner_eval.py score [--gold ...] [--split-file ...] [--split dev|test|all] (--snapshot | --catalogue <jsonl> | --runs <dir> ...)
      Parent-level micro P/R/F1 per field. --snapshot scores the as-reviewed tags (the release the partner saw);
      --catalogue <fetch .jsonl> scores the tags stored now.
      Several run dirs -> mean and spread across runs. Runs map to rows by data/partner_a_ids.json (row -> scheme id).
"""

import argparse
import glob
import json
import os
import random
import re
import statistics
import sys
from collections import defaultdict

import taxonomy as tx


FIELDS = ("need", "intervention", "who")
SOURCE = {"need": "scheme_type", "intervention": "what_it_gives", "who": "who_is_it_for"}
LABELS = {"need": set(tx.NEEDS), "intervention": set(tx.INTERVENTIONS), "who": set(tx.AGE_GROUPS) | set(tx.PROFILES)}
TERMS = {"scheme_type": tx.SCHEME_TYPE, "what_it_gives": tx.WHAT_IT_GIVES, "who_is_it_for": tx.WHO_IS_IT_FOR}

# Display spellings seen in partner sheets -> canonical term. Keys are normalised (see _norm).
ALIASES = {
    "scheme_type": {"mental health": "Mental Health", "education support": "Education Support"},
    "what_it_gives": {
        "helpline/hotline": "Helpline services",
        "psychological support": "Psychological support/Psychotherapy",
        "psychotherapy": "Psychological support/Psychotherapy",
    },
    "who_is_it_for": {
        "pre-school children": "Preschool children (4-6)",
        "primary school children": "Primary school children (7-12)",
    },
}


def _norm(s):
    s = re.sub(r"^\s*\d+[.,]\s*", "", s)  # "1, Protection from violence" / "2. Child ..."
    return re.sub(r"\s+", " ", s.replace("&", "and")).strip().lower()


def canonical(field, raw):
    """Canonical term for a display spelling, or None."""
    key = _norm(raw)
    by_name = {_norm(t.name): t.name for t in TERMS[field]}
    return by_name.get(key) or ALIASES[field].get(key) or by_name.get(_norm(tx.RENAMES.get(raw.strip(), "")))


def parents(field, terms):
    """NCSS parent labels of Schemes SG terms (static table, same as production)."""
    out = set()
    for t in TERMS[field]:
        if t.name in terms:
            out.update(t.age_group, t.profile)
    return out


# ---------- import-sheet ----------


def cmd_import_sheet(a):
    import openpyxl

    ws = openpyxl.load_workbook(a.xlsx, read_only=True).worksheets[0]
    rows, header = [], None
    for r in ws.iter_rows(values_only=True):
        cells = ["" if c is None else str(c) for c in r]
        if header is None:
            if cells and cells[0].strip().lower().startswith("s/no"):
                header = [c.strip() for c in cells]
            continue
        if not cells[0].strip().isdigit():
            continue
        c = dict(zip(header, cells))

        def get(prefix, c=c):
            return next(v for k, v in c.items() if k.lower().startswith(prefix))

        row = {
            "row": int(cells[0]),
            "programme": get("programme").strip(),
            "agency": get("agency").strip(),
            "overview": get("overview").strip(),
            "outcome": get("mapping outcome").strip(),
            "unmapped": [],
        }
        for field, prefix in (
            ("scheme_type", "scheme type (user"),
            ("who_is_it_for", "eligibility"),
            ("what_it_gives", "what you"),
        ):
            terms = []
            for part in re.split(r"\n+", get(prefix)):
                part = part.strip().rstrip(";")
                if not part or part.lower() == "nil":
                    continue
                name = canonical(field, part)
                (terms.append(name) if name else row["unmapped"].append(f"{field}: {part}"))
            row[field] = sorted(set(terms))
        rows.append(row)
    json.dump(rows, open(a.out, "w"), indent=1, ensure_ascii=False)
    print(f"{len(rows)} rows -> {a.out}")
    for r in rows:
        for u in r["unmapped"]:
            print(f"  row {r['row']}: not a vocabulary term, dropped: {u[:90]}")


# ---------- build-gold ----------


def _check(labels, field, where):
    bad = sorted(set(labels) - LABELS[field])
    if bad:
        sys.exit(f"{where}: not an NCSS {field} label: {bad}")


def cmd_build_gold(a):
    sheet = {r["row"]: r for r in json.load(open(a.sheet))}
    edits = {int(k): v for k, v in json.load(open(a.edits)).items()}
    missing = sorted(set(sheet) - set(edits))
    if missing:
        sys.exit(f"rows without an edit entry (use {{}} for 'appropriate as is'): {missing}")
    gold = []
    for n, r in sorted(sheet.items()):
        e = edits[n]
        g = {
            "row": n,
            "programme": r["programme"],
            "exclude": e.get("exclude"),
            "note": e.get("note", ""),
            "vocab_gap": e.get("vocab_gap", []),
        }
        for f in FIELDS:
            labels = parents(SOURCE[f], r[SOURCE[f]])
            fe = e.get(f, {})
            for op in ("add", "remove"):
                _check(fe.get(op, []), f, f"row {n} {f}.{op}")
            stale = sorted(set(fe.get("remove", [])) - labels)
            if stale:
                sys.exit(f"row {n} {f}.remove: {stale} not in as-reviewed parents {sorted(labels)}")
            g[f] = sorted((labels - set(fe.get("remove", []))) | set(fe.get("add", [])))
        gold.append(g)
    json.dump(gold, open(a.out, "w"), indent=1, ensure_ascii=False)
    scored = [g for g in gold if not g["exclude"]]
    print(f"gold: {len(gold)} rows, {len(scored)} scored, {len(gold) - len(scored)} excluded -> {a.out}")


# ---------- split ----------


def cmd_split(a):
    rows = sorted(g["row"] for g in json.load(open(a.gold)) if not g["exclude"])
    random.Random(a.seed).shuffle(rows)
    half = len(rows) // 2
    split = {"dev": sorted(rows[:half]), "test": sorted(rows[half:])}
    json.dump(split, open(a.out, "w"), indent=1)
    print(f"dev {len(split['dev'])} / test {len(split['test'])} -> {a.out}")


# ---------- fetch ----------

FETCH_FIELDS = [
    "scheme",
    "agency",
    "link",
    "description",
    "llm_description",
    "summary",
    "eligibility",
    "who_is_it_for",
    "what_it_gives",
    "scheme_type",
    "status",
    "created_at",
    "approved_at",
]


def cmd_fetch(a):
    """READ-ONLY. Match sheet rows to Firestore schemes by programme name (agency breaks ties)."""
    import firebase_admin
    from dotenv import dotenv_values
    from firebase_admin import credentials, firestore

    e = dotenv_values(a.env_file)
    if e.get("FB_PROJECT_ID") != a.project:
        sys.exit(f"{a.env_file} is for project {e.get('FB_PROJECT_ID')!r}, expected {a.project!r}")
    firebase_admin.initialize_app(
        credentials.Certificate(
            {
                "type": e["FB_TYPE"],
                "project_id": e["FB_PROJECT_ID"],
                "private_key_id": e["FB_PRIVATE_KEY_ID"],
                "private_key": e["FB_PRIVATE_KEY"].replace("\\n", "\n"),
                "client_email": e["FB_CLIENT_EMAIL"],
                "client_id": e["FB_CLIENT_ID"],
                "auth_uri": e["FB_AUTH_URI"],
                "token_uri": e["FB_TOKEN_URI"],
            }
        )
    )
    docs = [(d.id, d.to_dict()) for d in firestore.client().collection("schemes").stream()]
    by_name = defaultdict(list)
    for i, d in docs:
        by_name[_norm(d.get("scheme") or "")].append((i, d))
    by_id = dict(docs)
    manual = {int(k): v for k, v in json.load(open(a.manual_ids)).items()} if os.path.exists(a.manual_ids) else {}
    ids, picked, problems = {}, [], []
    for r in json.load(open(a.sheet)):
        if r["row"] in manual:
            cands = [(manual[r["row"]], by_id[manual[r["row"]]])] if manual[r["row"]] in by_id else []
        else:
            cands = by_name.get(_norm(r["programme"]), [])
        if len(cands) > 1:
            cands = [c for c in cands if _norm(r["agency"]) in _norm(c[1].get("agency") or "")] or cands
        if len(cands) != 1:
            problems.append(f"row {r['row']}: {len(cands)} matches")
            continue
        i, d = cands[0]
        ids[r["row"]] = i
        picked.append({"id": i, "row": r["row"], **{k: d.get(k) for k in FETCH_FIELDS}})
    json.dump(ids, open(a.ids, "w"), indent=1)
    with open(a.out, "w") as f:
        for p in picked:
            f.write(json.dumps(p, default=str) + "\n")
    print(f"{a.project}: {len(docs)} schemes; matched {len(ids)}/{len(ids) + len(problems)} rows -> {a.out}, {a.ids}")
    for p in problems:
        print("  " + p)
    for p in picked:
        if p.get("status") in ("inactive", "retired"):
            print(f"  row {p['row']}: status {p['status']}")


# ---------- score ----------


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 1.0
    r = tp / (tp + fn) if tp + fn else 1.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def score_once(gold, preds):
    """preds: row -> {field: set of parent labels}. Returns field -> (p, r, f1, tp, fp, fn) plus per-row misses."""
    out, misses = {}, defaultdict(list)
    for f in FIELDS:
        tp = fp = fn = 0
        for g in gold:
            p, t = preds[g["row"]][f], set(g[f])
            tp += len(p & t)
            fp += len(p - t)
            fn += len(t - p)
            if p != t:
                misses[g["row"]].append(f"{f}: +{sorted(p - t)} -{sorted(t - p)}")
        out[f] = (*prf(tp, fp, fn), tp, fp, fn)
    return out, misses


def _pred_from_tags(tags):
    return {f: parents(SOURCE[f], tags.get(SOURCE[f]) or []) for f in FIELDS}


def cmd_score(a):
    gold = [g for g in json.load(open(a.gold)) if not g["exclude"]]
    if a.split != "all":
        keep = set(json.load(open(a.split_file))[a.split])
        gold = [g for g in gold if g["row"] in keep]
    if a.snapshot:
        sheet = {r["row"]: r for r in json.load(open(a.sheet))}
        runs = [{g["row"]: _pred_from_tags(sheet[g["row"]]) for g in gold}]
    elif a.catalogue:
        stored = {r["row"]: r for r in map(json.loads, open(a.catalogue))}
        missing = [g["row"] for g in gold if g["row"] not in stored]
        if missing:
            sys.exit(f"{a.catalogue}: no scheme for rows {missing}")
        runs = [{g["row"]: _pred_from_tags(stored[g["row"]]) for g in gold}]
    else:
        import common  # production tagger: runs hold raw model output, production normalises it and derives age bands

        ids = {int(k): v for k, v in json.load(open(a.ids)).items()}
        runs = []
        for d in a.runs:
            res = {json.load(open(p))["id"]: json.load(open(p))["result"] for p in glob.glob(f"{d}/*.json")}
            missing = [g["row"] for g in gold if ids.get(g["row"]) not in res]
            if missing:
                sys.exit(f"{d}: no run for rows {missing}")
            tags = {i: common.tagger.parse_tagging_response(json.dumps(r)) for i, r in res.items()}
            runs.append({g["row"]: _pred_from_tags(tags[ids[g["row"]]]) for g in gold})
    scores = [score_once(gold, r) for r in runs]
    print(f"rows scored: {len(gold)} (split={a.split}); runs: {len(runs)}")
    for f in FIELDS:
        f1s = [s[0][f][2] for s in scores]
        p = statistics.mean(s[0][f][0] for s in scores)
        r = statistics.mean(s[0][f][1] for s in scores)
        spread = f" ±{statistics.pstdev(f1s):.3f}" if len(f1s) > 1 else ""
        tp, fp, fn = scores[0][0][f][3:]
        producible = parents(SOURCE[f], [t.name for t in TERMS[SOURCE[f]]])
        unreachable = sum(len(set(g[f]) - producible) for g in gold)
        print(
            f"  {f:13s} P={p:.2f} R={r:.2f} F1={statistics.mean(f1s):.3f}{spread}  "
            f"(run 1: tp={tp} fp={fp} fn={fn}; gold labels no term rolls up to: {unreachable})"
        )
    if a.verbose:
        print("\nrun 1 misses (+ predicted not in gold, - gold not predicted):")
        gaps = {g["row"]: g["vocab_gap"] for g in gold}
        for row, ms in sorted(scores[0][1].items()):
            print(f"  row {row}: " + " | ".join(ms) + (f"  [vocab gap: {', '.join(gaps[row])}]" if gaps[row] else ""))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("import-sheet")
    s.add_argument("xlsx")
    s.add_argument("--out", default="data/partner_a_sheet.json")
    s = sub.add_parser("build-gold")
    s.add_argument("--sheet", default="data/partner_a_sheet.json")
    s.add_argument("--edits", default="data/partner_a_edits.json")
    s.add_argument("--out", default="data/partner_a_gold.json")
    s = sub.add_parser("split")
    s.add_argument("--gold", default="data/partner_a_gold.json")
    s.add_argument("--seed", type=int, default=491)
    s.add_argument("--out", default="data/partner_a_split.json")
    s = sub.add_parser("fetch")
    s.add_argument("--env-file", required=True, help="functions .env with FB_* service-account vars")
    s.add_argument("--project", required=True, help="expected FB_PROJECT_ID (guards against the wrong env file)")
    s.add_argument("--sheet", default="data/partner_a_sheet.json")
    s.add_argument("--ids", default="data/partner_a_ids.json")
    s.add_argument("--out", default="data/partner_a_sample.jsonl")
    s.add_argument(
        "--manual-ids", default="data/partner_a_ids_manual.json", help="row -> scheme id, wins over name match"
    )
    s = sub.add_parser("score")
    s.add_argument("--gold", default="data/partner_a_gold.json")
    s.add_argument("--sheet", default="data/partner_a_sheet.json")
    s.add_argument("--split-file", default="data/partner_a_split.json")
    s.add_argument("--split", choices=["dev", "test", "all"], default="all")
    s.add_argument("--ids", default="data/partner_a_ids.json")
    s.add_argument("-v", "--verbose", action="store_true")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--snapshot", action="store_true")
    g.add_argument("--runs", nargs="+")
    g.add_argument("--catalogue", help="score the tags stored in the catalogue now (a fetch output .jsonl)")
    a = ap.parse_args()
    {
        "import-sheet": cmd_import_sheet,
        "build-gold": cmd_build_gold,
        "split": cmd_split,
        "fetch": cmd_fetch,
        "score": cmd_score,
    }[a.cmd](a)


if __name__ == "__main__":
    main()
