#!/usr/bin/env python3
"""Collect the description and the per-file patches of every PR in bench/data/agent_prs.jsonl.

Usage:
    python3 -I bench/collect_pr_claims.py [--workers 6]

Writes $WIRECHECK_EVAL_DATA/claims/<id>.json = {"id", "body", "files": [{path, status, patch}]}.
Nothing is cloned or executed; descriptions and patches are untrusted text.
GitHub returns at most 3,000 files per PR and omits the patch of very large files;
`truncated` marks a PR where either happened.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchlib as bl  # noqa: E402


def collect(item: dict, out_dir: Path) -> str:
    out = out_dir / f"{item['id']}.json"
    if out.exists():
        return "cached"
    repo, n = item["repo"], item["number"]
    try:
        pr = bl.gh_get(f"repos/{repo}/pulls/{n}", cache="pr")
        files: list[dict] = []
        truncated = False
        for page in range(1, 31):
            batch = bl.gh_get(f"repos/{repo}/pulls/{n}/files", {"per_page": 100, "page": page}, cache="prfiles")
            for f in batch:
                if "patch" not in f and f.get("changes"):
                    truncated = True
                files.append({"path": f["filename"], "status": f["status"], "patch": f.get("patch", "")})
            if len(batch) < 100:
                break
        else:
            truncated = True
    except bl.GhError as e:
        bl.write_json_atomic(out, {"id": item["id"], "error": str(e)[:300]})
        return "error"
    bl.write_json_atomic(
        out, {"id": item["id"], "body": pr.get("body") or "", "files": files, "truncated": truncated}
    )
    return "ok"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", type=Path, default=bl.BENCH_DIR / "data" / "agent_prs.jsonl")
    ap.add_argument("--out", type=Path, default=bl.EVAL_DATA / "claims")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    items = bl.read_jsonl(args.manifest)
    counts: dict[str, int] = {}
    with ThreadPoolExecutor(args.workers) as ex:
        for status in ex.map(lambda it: collect(it, args.out), items):
            counts[status] = counts.get(status, 0) + 1
    print(json.dumps(counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
