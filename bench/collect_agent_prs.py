#!/usr/bin/env python3
"""Collect a balanced sample of closed AI-agent pull requests on public Python repositories.

Usage (from any directory outside the clones):
    python3 -I bench/collect_agent_prs.py [--target 60] [--max-pages 40] [--seed 7]

Writes bench/data/agent_prs.jsonl (one PR per line). Resumable: rows already in the
manifest are kept and count toward the targets; GitHub responses are cached under
$WIRECHECK_EVAL_DATA/cache (default ~/wirecheck-eval-data/cache).

Agent identification (see bench/README.md for the verification of each identity):
  copilot      search  author:app/copilot-swe-agent      verify user.login == "Copilot"
  devin        search  author:app/devin-ai-integration   verify user.login == "devin-ai-integration[bot]"
  codex        search  head:codex/                       verify body links chatgpt.com/codex (branch via head:)
  claude_code  search  author:app/claude                 verify user.login == "claude[bot]"
               search  "Generated with Claude Code" in:body   verify body has the Claude Code footer
  cursor       search  author:app/cursor                 verify user.login == "cursor[bot]"
               search  head:cursor/                      verify body links cursor.com/agents (or
                                                         cursor.com/background-agent); branch via head:
A PR that verifies as more than one agent is dropped as ambiguous.

Only the search API and git are used (repository-scoped REST endpoints may be unavailable):
repository metadata comes from search/repositories, the head from refs/pull/<n>/head, and
the base and the changed files are reconstructed with git (see benchlib.resolve_pr_base).
Each repository is cloned once (blobless, bare) under $WIRECHECK_EVAL_DATA/clones, where
the runner reuses it.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchlib as bl  # noqa: E402

MANIFEST = bl.BENCH_DIR / "data" / "agent_prs.jsonl"

AGENT_QUERIES = {
    "copilot": ["author:app/copilot-swe-agent"],
    "devin": ["author:app/devin-ai-integration"],
    "codex": ["head:codex/"],
    "claude_code": ["author:app/claude", '"Generated with Claude Code" in:body'],
    "cursor": ["author:app/cursor", "head:cursor/"],
}

CLAUDE_FOOTER = re.compile(r"Generated with \[?Claude Code", re.I)
CODEX_LINK = re.compile(r"chatgpt\.com/codex", re.I)
CURSOR_LINK = re.compile(r"cursor\.com/(agents\?id=|background-agent)", re.I)


def identify(login: str, head_ref: str, body: str) -> list[str]:
    """Every agent whose identity rule this PR satisfies, with the evidence used."""
    body = body or ""
    hits = []
    if login == "Copilot" or login == "copilot-swe-agent[bot]":
        hits.append("copilot")
    if login == "devin-ai-integration[bot]":
        hits.append("devin")
    if head_ref.startswith("codex/") and CODEX_LINK.search(body):
        hits.append("codex")
    if login == "claude[bot]" or CLAUDE_FOOTER.search(body):
        hits.append("claude_code")
    if login == "cursor[bot]" or (head_ref.startswith("cursor/") and CURSOR_LINK.search(body)):
        hits.append("cursor")
    return hits


def evidence(agent: str, login: str, head_ref: str, body: str) -> str:
    if agent == "codex":
        return "head:codex/+body:chatgpt.com/codex"
    if agent == "claude_code":
        return "login:claude[bot]" if login == "claude[bot]" else "body:Generated with Claude Code"
    if agent == "cursor":
        return "login:cursor[bot]" if login == "cursor[bot]" else "head:cursor/+body:cursor.com/agents"
    return f"login:{login}"


def day_windows(start: dt.date, end: dt.date) -> list[str]:
    days = []
    d = start
    while d <= end:
        days.append(d.isoformat())
        d += dt.timedelta(days=1)
    return days


MAX_REPO_KB = 3_000_000  # skip repositories larger than ~3 GB (GitHub's `size`, full history with blobs)


def repo_ok(info: dict | None, min_stars: int) -> str | None:
    """None if the repository qualifies, else the reason it does not."""
    if not info:
        return "repo_unavailable"
    if info.get("private"):
        return "private"
    if info.get("fork"):
        return "fork"
    if (info.get("language") or "") != "Python":
        return "not_python"
    if (info.get("stargazers_count") or 0) < min_stars:
        return "stars"
    if (info.get("size") or 0) > MAX_REPO_KB:
        return "too_large"
    return None


def pr_record(cand: dict, info: dict, args) -> tuple[dict | None, str]:
    """Clone (once) and resolve head/base/changed files with git only."""
    repo, number = cand["repo"], cand["number"]
    try:
        with bl.repo_lock(repo):
            gitdir = bl.ensure_clone(repo)
            head = bl.fetch_pr_head(gitdir, number)
            if not head:
                return None, "head_unavailable"
            base, base_ref, method = bl.resolve_pr_base(
                gitdir, head, info.get("default_branch") or "main", cand["merged"], cand["created_at"]
            )
            if not base:
                return None, f"base:{method}"
            paths = bl.changed_paths(gitdir, base, head)
    except Exception as e:  # noqa: BLE001 - record and move on
        return None, f"git_error:{str(e)[:60]}"
    if len(paths) < 1 or len(paths) > args.max_files:
        return None, "file_count"
    py = [p for p in paths if p.endswith(".py")]
    src = [p for p in py if bl.is_source_py(p)]
    if not py:
        return None, "no_py"
    if not src:
        return None, "only_tests_or_docs"
    rec = {
        "id": f"{repo.replace('/', '__')}__pr{number}",
        "repo": repo,
        "number": number,
        "agent": cand["agent"],
        "identity": cand["identity"],
        "author": cand["author"],
        "merged": cand["merged"],
        "base_ref": base_ref,
        "base_method": method,
        "base_sha": base,
        "head_sha": head,
        "created_at": cand["created_at"],
        "closed_at": cand["closed_at"],
        "changed_files": len(paths),
        "py_files": len(py),
        "source_py_files": len(src),
        "stars": info.get("stargazers_count"),
        "html_url": cand["html_url"],
    }
    return rec, "ok"


def candidate(it: dict, agent: str) -> tuple[dict | None, str]:
    """Identity check on the search item (author login, body footer); None if it does not verify."""
    login = (it.get("user") or {}).get("login", "")
    body = it.get("body") or ""
    # the head-branch part of the codex/cursor rules is enforced by the head: search qualifier
    head_hint = {"codex": "codex/x", "cursor": "cursor/x"}.get(agent, "")
    hits = identify(login, head_hint, body)
    if agent not in hits:
        return None, "identity_unverified"
    if len(hits) > 1:
        return None, "identity_ambiguous"
    pr = it.get("pull_request") or {}
    created = it.get("created_at", "")
    if not ("2025-01-01" <= created[:10] <= "2026-12-31"):
        return None, "date"
    return {
        "repo": it["repository_url"].split("/repos/", 1)[1],
        "number": it["number"],
        "agent": agent,
        "identity": evidence(agent, login, head_hint, body),
        "author": login,
        "merged": bool(pr.get("merged_at")),
        "created_at": created,
        "closed_at": it.get("closed_at"),
        "html_url": it.get("html_url"),
    }, "ok"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", type=int, default=60, help="PRs per agent per outcome (merged / rejected)")
    ap.add_argument("--max-pages", type=int, default=40, help="search pages per agent/outcome bucket")
    ap.add_argument("--min-stars", type=int, default=50)
    ap.add_argument("--max-files", type=int, default=40)
    ap.add_argument("--per-repo", type=int, default=2, help="max PRs per repo per agent/outcome bucket")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--workers", type=int, default=4, help="parallel clones")
    ap.add_argument("--agents", default=",".join(AGENT_QUERIES))
    ap.add_argument("--start", default="2025-01-01")
    ap.add_argument("--end", default=min(dt.date.today() - dt.timedelta(days=1), dt.date(2026, 12, 31)).isoformat())
    ap.add_argument("--manifest", type=Path, default=MANIFEST)
    args = ap.parse_args()

    rows: dict[tuple[str, int], dict] = {}
    if args.manifest.exists():
        for r in bl.read_jsonl(args.manifest):
            rows[(r["repo"], r["number"])] = r
    stats_path = bl.EVAL_DATA / "cache" / "collect_agent_stats.json"
    stats: dict = {}  # exclusion reasons for this run (rows kept earlier count as already_in_manifest)

    def save() -> None:
        args.manifest.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(rows.values(), key=lambda r: (r["agent"], not r["merged"], r["repo"], r["number"]))
        tmp = args.manifest.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in ordered))
        tmp.replace(args.manifest)
        bl.write_json_atomic(stats_path, stats)

    days = day_windows(dt.date.fromisoformat(args.start), dt.date.fromisoformat(args.end))
    pool = ThreadPoolExecutor(max_workers=args.workers)

    def bump(bstats: dict, why: str) -> None:
        bstats["reasons"][why] = bstats["reasons"].get(why, 0) + 1

    seen_items: set[tuple[str, int]] = set()

    for agent in args.agents.split(","):
        queries = AGENT_QUERIES[agent]
        for merged in (True, False):
            bucket = f"{agent}/{'merged' if merged else 'rejected'}"
            bstats = stats.setdefault(bucket, {"search_pages": 0, "items": 0, "reasons": {}})

            def count(agent: str = agent, merged: bool = merged) -> int:
                return sum(1 for r in rows.values() if r["agent"] == agent and r["merged"] == merged)

            def per_repo(repo: str, agent: str = agent, merged: bool = merged) -> int:
                return sum(
                    1 for r in rows.values() if r["agent"] == agent and r["merged"] == merged and r["repo"] == repo
                )

            rng = random.Random(f"{args.seed}/{bucket}")
            order = days[:]
            rng.shuffle(order)
            pages = 0  # non-empty search pages
            calls = 0  # all search calls (empty days before an agent launched are cheap but not free)
            for i, day in enumerate(order):
                if count() >= args.target or pages >= args.max_pages or calls >= 3 * args.max_pages:
                    break
                agent_q = queries[i % len(queries)]
                q = (
                    f"is:pr is:public {'is:merged' if merged else 'is:unmerged'} is:closed "
                    f"language:python {agent_q} created:{day}"
                )
                try:
                    res = bl.search_issues(q, sort="created", order=rng.choice(["asc", "desc"]))
                except bl.GhError as e:
                    bl.log(f"search failed ({e.status}): {q}")
                    continue
                calls += 1
                items = res.get("items") or []
                if not items:
                    continue
                pages += 1
                bstats["search_pages"] += 1
                bstats["items"] += len(items)
                cands = []
                for it in items:
                    repo = it["repository_url"].split("/repos/", 1)[1]
                    key = (repo, it["number"])
                    if (agent, key) in seen_items:
                        continue
                    if key in rows:
                        seen_items.add((agent, key))
                        bump(bstats, "already_in_manifest")
                        continue
                    seen_items.add((agent, key))
                    c, why = candidate(it, agent)
                    if c is None:
                        bump(bstats, why)
                        continue
                    if it.get("state") != "closed":
                        bump(bstats, "not_closed")
                        continue
                    cands.append(c)
                infos = bl.repo_infos(sorted({c["repo"] for c in cands}))
                ok_cands = []
                for c in cands:
                    why = repo_ok(infos.get(c["repo"]), args.min_stars)
                    if why:
                        bump(bstats, why)
                    else:
                        ok_cands.append(c)
                rng.shuffle(ok_cands)
                # respect the per-repo cap before doing any git work
                picked, per = [], {}
                for c in ok_cands:
                    n = per_repo(c["repo"]) + per.get(c["repo"], 0)
                    if n >= args.per_repo:
                        bump(bstats, "per_repo_cap")
                        continue
                    per[c["repo"]] = per.get(c["repo"], 0) + 1
                    picked.append(c)
                picked = picked[: max(0, args.target - count()) + 4]
                results = list(pool.map(lambda c, infos=infos: pr_record(c, infos[c["repo"]], args), picked))
                for c, (rec, why) in zip(picked, results, strict=True):
                    bump(bstats, why)
                    if rec is None or count() >= args.target:
                        continue
                    rows[(c["repo"], c["number"])] = rec
                bl.log(f"{bucket}: day {day} page {pages}/{args.max_pages} items={len(items)} kept={count()}")
                save()
            save()
            bl.log(f"{bucket}: done with {count()} PRs after {pages} search pages")

    save()
    summary: dict[str, dict[str, int]] = {}
    for r in rows.values():
        s = summary.setdefault(r["agent"], {"merged": 0, "rejected": 0})
        s["merged" if r["merged"] else "rejected"] += 1
    print(json.dumps({"manifest": str(args.manifest), "total": len(rows), "per_agent": summary}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
