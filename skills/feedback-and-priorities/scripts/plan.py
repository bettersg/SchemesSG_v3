# /// script
# requires-python = ">=3.11"
# dependencies = ["tzdata; sys_platform == 'win32'"]
# ///
"""Compare the Notion Priorities rows with GitHub and print what should change. Read-only.

Usage: uv run --script plan.py rows.json --since YYYY-MM-DD [--github github.json]
       uv run --script plan.py --self-check
github.json ({"issues": [...], "prs": [...], "viewer": login}, gh JSON fields) replaces the live GitHub read, for evals.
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
MENTION = re.compile(r"(?:#|/issues/)(\d+)\b")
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


def plan(rows, issues, prs, since, today, me=""):
    by_number = {i["number"]: i for i in issues}
    out = {"me": me, "notion_updates": [], "label_changes": [], "merged_but_open": [], "not_rated": [], "not_sized": [], "new_issues": [],
           "problems": [], "github": {"assign_pr_authors": [], "mentioned_by_prs": [], "stale_assignments": [], "stale_prs": [],
                                      "unlinked_prs": []},
           "review": {"do_first": [], "large_unassigned": [], "stale_later": [], "stale_issues": []}}
    # days without activity: 6 months for old issues; common open source practice for assignments and pull requests
    old, quiet_assigned, quiet_pr = ((date.fromisoformat(today) - timedelta(days=d)).isoformat() for d in (183, 14, 21))
    open_pr, merged_pr, authors, mentioned = {}, {}, {}, {}
    for pr in prs:
        if pr.get("headRefName") == "stg":  # a release to main repeats its fixes' "Closes #123" but fixes nothing itself
            continue
        author = pr.get("author") or {}
        person = "" if author.get("is_bot") else author.get("login", "")
        text = f"{pr['title']}\n{pr['body'] or ''}"
        closes = [int(n) for n in CLOSES.findall(text)]
        when = pr.get("mergedAt") if pr["state"] == "MERGED" else pr.get("createdAt") if pr["state"] == "OPEN" else None
        if person and when and sg_date(when) >= since:  # only new mentions, so each is raised once
            for n in sorted({int(n) for n in MENTION.findall(text)} - set(closes)):
                mentioned.setdefault(n, []).append(pr["number"])
        target = {"OPEN": open_pr, "MERGED": merged_pr}.get(pr["state"])
        if target is not None:
            for n in closes:
                target.setdefault(n, []).append(pr["number"])
                if person:
                    authors.setdefault(n, []).append(person)
        if pr["state"] == "OPEN":
            item = {"pr": pr["number"], "title": pr["title"], "author": author.get("login", ""), "base": pr.get("baseRefName", "")}
            if sg_date(pr["updatedAt"]) < quiet_pr:
                out["github"]["stale_prs"].append(item | {"updated": sg_date(pr["updatedAt"]), "draft": pr["isDraft"]})
            if person and person != me and not closes:
                out["github"]["unlinked_prs"].append(item)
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
        assigned = [a["login"] for a in issue["assignees"]] + authors.get(n, [])
        if not is_open:  # only add names, so credit already given for finished work stays
            assigned = [x.strip() for x in (row.get("assigned") or "").split(",") if x.strip()] + assigned
        assigned = ", ".join(dict.fromkeys(assigned))
        if not is_open:
            status = "Not planned" if issue["stateReason"] in ("NOT_PLANNED", "DUPLICATE") else "Done"
        elif n in open_pr:
            status = "In progress"
        else:  # keep a hand-set In progress while someone is on it; anything closed was reopened
            status = "In progress" if row["status"] == "In progress" and assigned else "To do"
        want = {
            "status": status,
            "assigned": assigned,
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
        if not row.get("effort"):
            out["not_sized"].append(item)
        elif row["effort"] == "Large" and not want["assigned"]:
            out["review"]["large_unassigned"].append(item)
        labels, wanted = {x["name"] for x in issue["labels"]} & LEVELS, wanted_labels(score(row))
        if wanted is None:
            out["not_rated"].append({"issue": n, "title": row["title"]})
        elif len(labels) != 1 or not labels <= wanted:
            keep = max(labels & wanted, default="")
            out["label_changes"].append({"issue": n, "title": row["title"], "remove": sorted(labels - {keep}),
                                         "add": "" if keep else max(wanted)})
    for i in issues:
        if i["state"] != "OPEN":
            continue
        n, item, assignees = i["number"], {"issue": i["number"], "title": i["title"]}, [a["login"] for a in i["assignees"]]
        missing = [a for a in dict.fromkeys(authors.get(n, [])) if a not in assignees and a != me]
        if missing:
            out["github"]["assign_pr_authors"].append(item | {"add": missing, "assigned": assignees})
        if n in mentioned:
            out["github"]["mentioned_by_prs"].append(item | {"prs": mentioned[n]})
        if assignees and n not in open_pr and n not in merged_pr and sg_date(i["updatedAt"]) < quiet_assigned:
            out["github"]["stale_assignments"].append(item | {"assigned": assignees, "updated": sg_date(i["updatedAt"])})
        if n in seen:
            continue
        if sg_date(i["createdAt"]) >= since:
            out["new_issues"].append(item | {"labels": [x["name"] for x in i["labels"]], "url": i["url"]})
        elif sg_date(i["updatedAt"]) < old:
            out["review"]["stale_issues"].append(item | {"updated": sg_date(i["updatedAt"])})
    return out


def self_check():
    def issue(n, state="OPEN", reason="", closed=None, labels=(), who=()):
        return {"number": n, "state": state, "stateReason": reason, "closedAt": closed, "createdAt": "2026-12-20T00:00:00Z",
                "updatedAt": "2026-12-20T00:00:00Z", "assignees": [{"login": w} for w in who], "labels": [{"name": x} for x in labels],
                "title": f"i{n}", "url": f"u/{n}"}

    def row(n, status="To do", **kw):
        base = {"url": f"p{n}", "issue_url": f"https://x/issues/{n}", "title": f"r{n}", "status": status,
                "bad": "Minor", "who": "A small group", "feedback_count": 1, "in_grid": True}
        return base | kw

    def pr(n, body, state="OPEN", by="bob", updated="2026-12-27T00:00:00Z", head="feat"):
        return {"number": n, "state": state, "title": f"pr{n}", "body": body, "isDraft": False, "updatedAt": updated,
                "author": {"login": by, "is_bot": by.startswith("app/")}, "headRefName": head,
                "createdAt": updated, "mergedAt": updated if state == "MERGED" else None,
                "baseRefName": "main" if head == "stg" else "stg"}

    issues = [issue(1, "CLOSED", "COMPLETED", "2026-12-23T17:00:00Z"), issue(2, "CLOSED", "NOT_PLANNED", "2026-12-24T01:00:00Z"),
              issue(3, labels=["priority: low"]), issue(4, who=["ann"], labels=["priority: good-to-have"]),
              issue(5, labels=["priority: low"]), issue(6), issue(7, labels=["priority: medium"]), issue(8)]
    rows = [row(1), row(2), row(3, "Done", in_grid=False), row(4), row(5, "In progress"),
            row(7, bad="Could harm someone"), row(8, bad=None)]
    prs = [pr(90, "Fixes #4"), pr(94, "Closes #4", by="ann"), pr(91, "closes #5, refs #3", "MERGED", "app/ci"),
           pr(92, "", by="cy", updated="2026-11-01T00:00:00Z")]
    got = plan(rows, issues, prs, "2026-12-01", "2026-12-28")
    sets = {u["issue"]: u["set"] for u in got["notion_updates"]}
    assert sets == {1: {"status": "Done", "closed_on": "2026-12-24", "in_grid": False},
                    2: {"status": "Not planned", "closed_on": "2026-12-24", "in_grid": False},
                    3: {"status": "To do", "in_grid": True}, 4: {"status": "In progress", "assigned": "ann, bob"},
                    5: {"status": "To do"}}, sets  # In progress with nobody on it, since the merged PR is a bot's
    assert [m["issue"] for m in got["merged_but_open"]] == [5]
    assert got["label_changes"] == [{"issue": 7, "title": "r7", "remove": ["priority: medium"], "add": "priority: high"}]
    assert [x["issue"] for x in got["not_rated"]] == [8] and [x["issue"] for x in got["new_issues"]] == [6]
    assert [x["issue"] for x in got["not_sized"]] == [3, 4, 5, 7, 8]
    assert got["review"] == {"do_first": [{"issue": 7, "title": "r7"}], "large_unassigned": [], "stale_later": [], "stale_issues": []}
    quiet = {"pr": 92, "title": "pr92", "author": "cy", "base": "stg"}
    assert got["github"] == {"assign_pr_authors": [{"issue": 4, "title": "i4", "add": ["bob"], "assigned": ["ann"]}], "mentioned_by_prs": [],
                             "stale_assignments": [],
                             "stale_prs": [quiet | {"updated": "2026-11-01", "draft": False}], "unlinked_prs": [quiet]}, got["github"]
    ment = [pr(97, "Refs #3, see https://x/issues/6, closes #7", by="dee"), pr(98, "see #8", "MERGED", by="eve", updated="2026-11-01T00:00:00Z")]
    ment = plan([], issues + [issue(7)], ment, "2026-12-01", "2026-12-28")["github"]["mentioned_by_prs"]
    assert [(x["issue"], x["prs"]) for x in ment] == [(3, [97]), (6, [97])], ment  # not 7 (closed by it), not 8 (old)
    mine = plan(rows, issues, prs, "2026-12-01", "2026-12-28", me="bob")["github"]
    assert not mine["assign_pr_authors"] and plan(rows, issues, prs, "2026-12-01", "2026-12-28", me="cy")["github"]["unlinked_prs"] == []
    release = plan([row(6)], issues, [pr(95, "Closes #6", "MERGED", by="rel", head="stg")], "2026-12-01", "2026-12-28")
    assert not release["merged_but_open"] and not release["notion_updates"] and not release["github"]["assign_pr_authors"]
    done = row(1, "Done", assigned="x, y", closed_on="2026-12-24", in_grid=False)
    assert not plan([done], issues, [], "2026-12-01", "2026-12-28")["notion_updates"]  # credit isn't cleared
    added = plan([done], issues, [pr(96, "Fixes #1", "MERGED", by="z")], "2026-12-01", "2026-12-28")["notion_updates"]
    assert [u["set"] for u in added] == [{"assigned": "x, y, z"}]
    assert [u["set"] for u in plan([row(4, "In progress")], issues, [], "2026-12-01", "2026-12-28")["notion_updates"]] == [{"assigned": "ann"}]
    later = plan([row(6, effort="Large", last_feedback="2026-12-20")], issues, [], "2027-08-01", "2027-08-01")
    assert [x["issue"] for x in later["review"]["large_unassigned"]] == [6] and [x["issue"] for x in later["review"]["stale_later"]] == [6]
    assert [x["issue"] for x in later["review"]["stale_issues"]] == [3, 4, 5, 7, 8]
    assert [(x["issue"], x["assigned"]) for x in later["github"]["stale_assignments"]] == [(4, ["ann"])]
    assert not plan([row(6, effort="Large")], issues, [pr(93, "Closes #6")], "2027-08-01", "2027-08-01")["review"]["large_unassigned"]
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
            fields = "number,state,stateReason,closedAt,createdAt,updatedAt,assignees,labels,title,url"
            data = {"issues": gh("issue", fields), "prs": gh("pr", "number,state,title,body,author,isDraft,createdAt,mergedAt,updatedAt,baseRefName,headRefName"),
                    "viewer": subprocess.run([shutil.which("gh"), "api", "user", "--jq", ".login"], capture_output=True, encoding="utf-8").stdout.strip()}
        rows = json.load(open(args.rows, encoding="utf-8"))
        print(json.dumps(plan(rows, data["issues"], data["prs"], args.since, args.today, data.get("viewer", "")), indent=1, ensure_ascii=False))
