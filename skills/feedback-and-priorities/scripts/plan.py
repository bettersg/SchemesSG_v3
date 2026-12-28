# /// script
# requires-python = ">=3.11"
# dependencies = ["tzdata; sys_platform == 'win32'"]
# ///
"""Compare the Notion Priorities rows with GitHub and print what should change. Read-only.

Usage: uv run --script plan.py rows.json --since YYYY-MM-DD [--github github.json]
       uv run --script plan.py --self-check
github.json ({"issues": [...], "prs": [...]}, gh JSON fields) replaces the live GitHub read, for evals.
rows.json: list of rows with url, issue_url, title, status, assigned, closed_on, bad, who, effort, feedback_count,
last_feedback, in_grid
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

REPO = "bettersg/SchemesSG_v3"
BAD = {"Could harm someone": 4, "Stops people": 3, "Makes it harder": 2, "Minor": 1}
WHO = {"Most visitors": 3, "Search and chat users": 2, "A small group": 1}
CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+(?:bettersg/SchemesSG_v3)?#(\d+)", re.I)
LEVELS = {"priority: high", "priority: medium", "priority: low", "priority: good-to-have"}
LIMIT = 2000


def gh(kind, fields):
    exe = shutil.which("gh")
    if not exe:
        sys.exit("GitHub CLI not found. Install it from https://cli.github.com, then run: gh auth login")
    done = subprocess.run([exe, kind, "list", "--state", "all", "--limit", str(LIMIT), "--json", fields, "--repo", REPO],
                          capture_output=True, encoding="utf-8")
    if done.returncode:
        sys.exit(f"GitHub read failed. If you aren't signed in, run: gh auth login\n{done.stderr.strip()}")
    found = json.loads(done.stdout)
    if len(found) >= LIMIT:  # a cut-off list would report wrong statuses
        sys.exit(f"The repo has {LIMIT} or more {kind}s. Raise LIMIT in plan.py")
    return found


def sg_date(stamp):
    return datetime.fromisoformat(stamp).astimezone(ZoneInfo("Asia/Singapore")).date().isoformat()


def score(row):
    """Must match the Score formula in Notion."""
    if not row.get("bad") or not row.get("who"):
        return 0
    harm = 10 if row["bad"] == "Could harm someone" else 0
    return BAD[row["bad"]] * WHO[row["who"]] + min(row.get("feedback_count") or 0, 5) + harm


def wanted_labels(points):
    if points == 0:
        return None
    if points >= 7:
        return {"priority: high"}
    return {"priority: medium"} if points >= 4 else {"priority: low", "priority: good-to-have"}


def plan(rows, issues, prs, since, today):
    by_number = {i["number"]: i for i in issues}
    open_pr, merged_pr = {}, {}
    for pr in prs:
        target = {"OPEN": open_pr, "MERGED": merged_pr}.get(pr["state"])
        if target is not None:
            for n in CLOSES.findall(f"{pr['title']}\n{pr['body'] or ''}"):
                target.setdefault(int(n), []).append(pr["number"])
    out = {"notion_updates": [], "label_changes": [], "merged_but_open": [], "not_rated": [], "new_issues": [], "problems": [],
           "review": {"do_first": [], "large_unassigned": [], "stale_later": []}}
    old = (date.fromisoformat(today) - timedelta(days=183)).isoformat()
    seen = set()
    for row in rows:
        match = re.search(r"/issues/(\d+)", row.get("issue_url") or "")
        issue = by_number.get(int(match[1])) if match else None
        if not issue:
            out["problems"].append(f"No GitHub issue found for: {row['title']}")
            continue
        n = issue["number"]
        if n in seen:
            out["problems"].append(f"#{n} is on the page twice")
        seen.add(n)
        is_open = issue["state"] == "OPEN"
        if not is_open:
            status = "Not planned" if issue["stateReason"] in ("NOT_PLANNED", "DUPLICATE") else "Done"
        elif n in open_pr:
            status = "In progress"
        else:  # keep a hand-set In progress; anything closed was reopened
            status = row["status"] if row["status"] in ("To do", "In progress") else "To do"
        want = {
            "status": status,
            "assigned": ", ".join(a["login"] for a in issue["assignees"]),
            "closed_on": "" if is_open else sg_date(issue["closedAt"]),
            "in_grid": is_open,
        }
        have = {"status": row["status"], "assigned": row.get("assigned") or "",
                "closed_on": (row.get("closed_on") or "")[:10], "in_grid": bool(row.get("in_grid"))}
        change = {k: v for k, v in want.items() if v != have[k]}
        if change:
            out["notion_updates"].append({"issue": n, "title": row["title"], "page": row["url"], "from": have["status"], "set": change})
        if not is_open:
            continue
        if n in merged_pr:
            out["merged_but_open"].append({"issue": n, "title": row["title"], "merged_prs": merged_pr[n]})
        item = {"issue": n, "title": row["title"]}
        if row.get("bad") == "Could harm someone":
            out["review"]["do_first"].append(item)
        elif 0 < score(row) < 7 and sg_date(issue["createdAt"]) < old and (row.get("last_feedback") or "")[:10] < old:
            out["review"]["stale_later"].append(item | {"last_feedback": row.get("last_feedback")})
        if row.get("effort") == "Large" and not issue["assignees"]:
            out["review"]["large_unassigned"].append(item)
        labels, wanted = {x["name"] for x in issue["labels"]} & LEVELS, wanted_labels(score(row))
        if wanted is None:
            out["not_rated"].append({"issue": n, "title": row["title"]})
        elif len(labels) != 1 or not labels <= wanted:
            keep = max(labels & wanted, default="")
            out["label_changes"].append({"issue": n, "title": row["title"], "remove": sorted(labels - {keep}),
                                         "add": "" if keep else max(wanted)})
    for i in issues:
        if i["state"] == "OPEN" and i["number"] not in seen and sg_date(i["createdAt"]) >= since:
            out["new_issues"].append({"issue": i["number"], "title": i["title"], "labels": [x["name"] for x in i["labels"]], "url": i["url"]})
    return out


def self_check():
    def issue(n, state="OPEN", reason="", closed=None, labels=(), who=()):
        return {"number": n, "state": state, "stateReason": reason, "closedAt": closed, "createdAt": "2026-12-20T00:00:00Z",
                "assignees": [{"login": w} for w in who], "labels": [{"name": x} for x in labels], "title": f"i{n}", "url": f"u/{n}"}

    def row(n, status="To do", **kw):
        base = {"url": f"p{n}", "issue_url": f"https://x/issues/{n}", "title": f"r{n}", "status": status,
                "bad": "Minor", "who": "A small group", "feedback_count": 1, "in_grid": True}
        return base | kw

    issues = [issue(1, "CLOSED", "COMPLETED", "2026-12-23T17:00:00Z"), issue(2, "CLOSED", "NOT_PLANNED", "2026-12-24T01:00:00Z"),
              issue(3, labels=["priority: low"]), issue(4, who=["ann"], labels=["priority: good-to-have"]),
              issue(5, labels=["priority: low"]), issue(6), issue(7, labels=["priority: medium"]), issue(8)]
    rows = [row(1), row(2), row(3, "Done", in_grid=False), row(4), row(5, "In progress"),
            row(7, bad="Could harm someone"), row(8, bad=None)]
    prs = [{"number": 90, "state": "OPEN", "title": "x", "body": "Fixes #4"}, {"number": 91, "state": "MERGED", "title": "x", "body": "closes #5, refs #3"}]
    got = plan(rows, issues, prs, "2026-12-01", "2026-12-28")
    sets = {u["issue"]: u["set"] for u in got["notion_updates"]}
    assert sets == {1: {"status": "Done", "closed_on": "2026-12-24", "in_grid": False},
                    2: {"status": "Not planned", "closed_on": "2026-12-24", "in_grid": False},
                    3: {"status": "To do", "in_grid": True}, 4: {"status": "In progress", "assigned": "ann"}}, sets
    assert [m["issue"] for m in got["merged_but_open"]] == [5]
    assert got["label_changes"] == [{"issue": 7, "title": "r7", "remove": ["priority: medium"], "add": "priority: high"}]
    assert [x["issue"] for x in got["not_rated"]] == [8] and [x["issue"] for x in got["new_issues"]] == [6]
    assert got["review"] == {"do_first": [{"issue": 7, "title": "r7"}], "large_unassigned": [], "stale_later": []}
    later = plan([row(6, effort="Large", last_feedback="2026-12-20")], issues, [], "2027-08-01", "2027-08-01")["review"]
    assert [x["issue"] for x in later["large_unassigned"]] == [6] and [x["issue"] for x in later["stale_later"]] == [6]
    assert not plan([row(6, last_feedback="2027-07-01")], issues, [], "2027-08-01", "2027-08-01")["review"]["stale_later"]
    both = plan([row(9)], [issue(9, labels=["priority: low", "priority: good-to-have"])], [], "2026-12-01", "2026-12-28")
    assert both["label_changes"] == [{"issue": 9, "title": "r9", "remove": ["priority: good-to-have"], "add": ""}]
    print("self-check passed")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("rows", nargs="?")
    ap.add_argument("--since")
    ap.add_argument("--github")
    ap.add_argument("--today", default=datetime.now(ZoneInfo("Asia/Singapore")).date().isoformat())
    ap.add_argument("--self-check", action="store_true")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.self_check:
        self_check()
    else:
        if not args.rows or not args.since:
            ap.error("rows.json and --since are required")
        if args.github:
            data = json.load(open(args.github, encoding="utf-8"))
        else:
            fields = "number,state,stateReason,closedAt,createdAt,assignees,labels,title,url"
            data = {"issues": gh("issue", fields), "prs": gh("pr", "number,state,title,body")}
        print(json.dumps(plan(json.load(open(args.rows, encoding="utf-8")), data["issues"], data["prs"], args.since, args.today), indent=1, ensure_ascii=False))
