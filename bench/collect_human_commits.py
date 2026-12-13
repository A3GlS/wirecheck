#!/usr/bin/env python3
"""Collect recent human-authored commits from popular pure-Python projects (false-alarm study).

Usage (from any directory outside the clones):
    python3 -I bench/collect_human_commits.py [--per-repo 100]

For each project: verify via the GitHub search API that its primary language is Python,
make a blobless bare clone under $WIRECHECK_EVAL_DATA/clones (default
~/wirecheck-eval-data/clones), walk the default branch newest first and keep the first
N commits that
  * are not merge commits (exactly one parent),
  * were not authored or committed by a bot (``[bot]`` in name/email, dependabot,
    pre-commit-ci, renovate, github-actions, ...),
  * carry no AI-agent marker in the message (Claude Code footer or co-author, Copilot,
    Devin, Cursor agent or Codex co-author/links), so the sample stays human-written,
  * touch at least one ``.py`` file.
Writes bench/data/human_commits.jsonl. No author names or e-mail addresses are stored.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchlib as bl  # noqa: E402

MANIFEST = bl.BENCH_DIR / "data" / "human_commits.jsonl"

REPOS = [
    "psf/requests",
    "pallets/flask",
    "pallets/click",
    "encode/httpx",
    "fastapi/fastapi",  # formerly tiangolo/fastapi
    "pydantic/pydantic",
    "django/django",
    "python-poetry/poetry",
]

BOT_RE = re.compile(
    r"\[bot\]|dependabot|pre-commit-ci|renovate|github-actions|actions-user|allcontributors|"
    r"weblate|transifex|\bbors\b|mergify|copilot|devin-ai|cursoragent",
    re.I,
)
AI_MARKERS = re.compile(
    r"Generated with \[?Claude Code|Co-Authored-By:\s*Claude|noreply@anthropic\.com|"
    r"Co-authored-by:\s*Copilot|copilot-swe-agent|devin-ai-integration|cursoragent|"
    r"Co-authored-by:\s*Cursor|chatgpt\.com/codex|Co-authored-by:\s*(?:OpenAI\s*)?Codex|"
    r"Co-authored-by:\s*(?:Gemini|Jules|Aider|Windsurf|Cline)",
    re.I,
)

SEP_FIELD, SEP_REC = "\x1f", "\x1e"


def walk(gitdir: Path, branch: str, want: int, max_scan: int) -> tuple[list[dict], dict]:
    fmt = SEP_FIELD.join(["%H", "%P", "%an", "%ae", "%cn", "%ce", "%cI", "%B"]) + SEP_REC
    out = bl.git(gitdir, "log", branch, f"-n{max_scan}", f"--format={fmt}").stdout
    kept, reasons = [], {}

    def bump(k: str) -> None:
        reasons[k] = reasons.get(k, 0) + 1

    for rec in out.split(SEP_REC):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, parents, an, ae, cn, ce, date, body = (rec.split(SEP_FIELD) + [""] * 8)[:8]
        parents = parents.split()
        if len(parents) != 1:
            bump("merge_or_root")
            continue
        if BOT_RE.search(f"{an} {ae}") or BOT_RE.search(f"{cn} {ce}"):
            bump("bot")
            continue
        if AI_MARKERS.search(body):
            bump("ai_marker")
            continue
        paths = [
            p
            for p in bl.git(
                gitdir, "diff-tree", "--no-commit-id", "-r", "--name-only", "--no-renames", sha
            ).stdout.splitlines()
            if p
        ]
        py = [p for p in paths if p.endswith(".py")]
        if not py:
            bump("no_py")
            continue
        bump("ok")
        kept.append(
            {
                "sha": sha,
                "parent": parents[0],
                "committed_at": date,
                "changed_files": len(paths),
                "py_files": len(py),
                "source_py_files": sum(1 for p in py if bl.is_source_py(p)),
            }
        )
        if len(kept) >= want:
            break
    return kept, reasons


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--per-repo", type=int, default=100)
    ap.add_argument("--max-scan", type=int, default=3000, help="commits to scan per repo")
    ap.add_argument("--repos", default=",".join(REPOS))
    ap.add_argument("--manifest", type=Path, default=MANIFEST)
    args = ap.parse_args()

    repos = args.repos.split(",")
    infos = bl.repo_infos(repos)
    rows, summary = [], {}
    for repo in repos:
        info = infos.get(repo)
        if not info:
            bl.log(f"{repo}: not found via search; skipped")
            summary[repo] = {"error": "not found"}
            continue
        if info.get("language") != "Python":
            bl.log(f"{repo}: primary language is {info.get('language')}; skipped")
            summary[repo] = {"error": f"language {info.get('language')}"}
            continue
        gitdir = bl.ensure_clone(repo)
        branch = info.get("default_branch") or "main"
        kept, reasons = walk(gitdir, branch, args.per_repo, args.max_scan)
        for k in kept:
            k.update(
                id=f"{repo.replace('/', '__')}__{k['sha'][:12]}",
                repo=repo,
                branch=branch,
                html_url=f"https://github.com/{repo}/commit/{k['sha']}",
            )
            rows.append(k)
        summary[repo] = {
            "kept": len(kept),
            "stars": info.get("stargazers_count"),
            "newest": kept[0]["committed_at"] if kept else None,
            "oldest": kept[-1]["committed_at"] if kept else None,
            "scan": reasons,
        }
        bl.log(f"{repo}: kept {len(kept)} ({reasons})")
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    bl.write_json_atomic(bl.EVAL_DATA / "cache" / "collect_human_summary.json", summary)
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
