#!/usr/bin/env python3
"""Run wirecheck on every pull request in bench/data/agent_prs.jsonl.

Usage (from any directory outside the clones):
    python3 -I bench/run_agent_study.py [--workers 3] [--timeout 600] [--limit N --seed S]
                                        [--agents codex,devin] [--ids id1,id2] [--retry-errors] [--force]

For each PR: one blobless bare clone per repository under $WIRECHECK_EVAL_DATA/clones
(reused across PRs), fetch ``refs/pull/<n>/head`` and the base commit, check out the head
in a fresh detached worktree, and run (cwd = worktree)

    python3 -P -s -m wirecheck check --base <merge-base(base, head)> --format json --no-cache

with PYTHONPATH pointing at this repository's src/. ``-P`` keeps the (untrusted) worktree
off sys.path. Set WIRECHECK_CMD to replace the command (``{base}`` is substituted), e.g.
a stub that reports nothing:

    export WIRECHECK_CMD="python3 -I -c 'import json; print(json.dumps({\"findings\": []}))'"

Each result (findings JSON, or the error) is written to
$WIRECHECK_EVAL_DATA/results/<id>.json. Re-running skips finished PRs; errors and timeouts
are retried only with --retry-errors.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchlib as bl  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", type=Path, default=bl.BENCH_DIR / "data" / "agent_prs.jsonl")
    ap.add_argument("--results", type=Path, default=bl.EVAL_DATA / "results")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=600, help="seconds per wirecheck run")
    ap.add_argument("--limit", type=int, default=0, help="run only N PRs (after a seeded shuffle)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--agents", default="", help="comma-separated agent filter")
    ap.add_argument("--ids", default="", help="comma-separated id filter")
    ap.add_argument("--retry-errors", action="store_true")
    ap.add_argument("--force", action="store_true", help="re-run finished PRs too")
    ap.add_argument("--keep-worktrees", action="store_true", help="debugging: leave worktrees in place")
    args = ap.parse_args()

    items = bl.read_jsonl(args.manifest)
    if args.agents:
        keep = set(args.agents.split(","))
        items = [r for r in items if r["agent"] in keep]
    if args.ids:
        keep = set(args.ids.split(","))
        items = [r for r in items if r["id"] in keep]
    if args.limit:
        random.Random(args.seed).shuffle(items)
        items = items[: args.limit]
    counts = bl.run_study(
        items,
        args.results,
        workers=args.workers,
        timeout=args.timeout,
        retry_errors=args.retry_errors,
        force=args.force,
        keep=args.keep_worktrees,
    )
    print(json.dumps({"ran": counts, "results": str(args.results)}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
