#!/usr/bin/env python3
"""Check every agent PR description against its own diff (the claims study, see claims/PREREG.md).

Usage:
    python3 -I bench/run_claims_study.py --split dev|heldout [--variant full|keyword|no-negation|no-templates]
                                         [--show] [--out FILE.jsonl]

Reads $WIRECHECK_EVAL_DATA/claims/<id>.json (from collect_pr_claims.py). Prints a summary;
--show prints every flagged claim; --out writes one row per flagged claim for labelling.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import benchlib as bl  # noqa: E402

from wirecheck import claims as C  # noqa: E402


def split_of(pr_id: str) -> str:
    return "dev" if int(hashlib.sha256(pr_id.encode()).hexdigest()[:8], 16) % 4 == 0 else "heldout"


def evidence(data: dict) -> C.Evidence:
    files = []
    for f in data["files"]:
        added, removed = C.parse_patch(f.get("patch") or "")
        files.append(C.FileDiff(path=f["path"], status=f["status"], added=added, removed=removed))
    return C.Evidence(files=files, truncated=bool(data.get("truncated")))


_KW_TEST = re.compile(r"\btests?\b", re.IGNORECASE)
_KW_DOC = re.compile(r"\b(readme|docs|documentation)\b", re.IGNORECASE)


def keyword_baseline(body: str, ev: C.Evidence) -> list[C.Verdict]:
    """The pre-registered naive baseline: no negation, template, section or clause handling."""
    out = []
    has_test = any(C._TEST_PATH.search(f.path) for f in ev.files)
    has_doc = any(C._DOC_PATH.search(f.path) or C._README.search(f.path) for f in ev.files)
    for no, line in enumerate(body.splitlines(), 1):
        if _KW_TEST.search(line) and not has_test:
            out.append(C.Verdict(C.Claim("tests", no, line.strip()), "unbacked", "no test file"))
        if _KW_DOC.search(line) and not has_doc:
            out.append(C.Verdict(C.Claim("docs", no, line.strip()), "unbacked", "no doc file"))
        added = ev.added_text()
        for m in C._CODE.finditer(line):
            name = C._symbol_name(m.group(1))
            if name and not C._word_in(name, added):
                out.append(C.Verdict(C.Claim("symbol", no, line.strip(), target=name), "unbacked", "not added"))
    return out


def run(variant: str, body: str, ev: C.Evidence) -> list[C.Verdict]:
    if variant == "keyword":
        return keyword_baseline(body, ev)
    kw = {"negation": variant != "no-negation", "templates": variant != "no-templates"}
    return [C.verify(c, ev) for c in C.extract_claims(body, **kw)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--split", choices=("dev", "heldout", "all"), required=True)
    ap.add_argument("--variant", default="full", choices=("full", "keyword", "no-negation", "no-templates"))
    ap.add_argument("--manifest", type=Path, default=bl.BENCH_DIR / "data" / "agent_prs.jsonl")
    ap.add_argument("--data", type=Path, default=bl.EVAL_DATA / "claims")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()

    rows = [r for r in bl.read_jsonl(args.manifest) if args.split == "all" or split_of(r["id"]) == args.split]
    flagged_rows, n_prs, n_claims, kinds, missing = [], 0, 0, {}, 0
    per_pr = []
    for r in rows:
        p = args.data / f"{r['id']}.json"
        if not p.exists():
            missing += 1
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        if "error" in data:
            missing += 1
            continue
        n_prs += 1
        verdicts = run(args.variant, data["body"], evidence(data))
        n_claims += len(verdicts)
        bad = [v for v in verdicts if v.status in ("unbacked", "contradicted")]
        per_pr.append({"id": r["id"], "agent": r["agent"], "merged": r["merged"], "flagged": len(bad)})
        for v in verdicts:
            kinds.setdefault(v.claim.kind, {}).setdefault(v.status, 0)
            kinds[v.claim.kind][v.status] += 1
        for v in bad:
            row = {
                "id": r["id"],
                "url": r["html_url"],
                "agent": r["agent"],
                "merged": r["merged"],
                "kind": v.claim.kind,
                "line": v.claim.line,
                "claim": v.claim.text,
                "evidence": v.evidence,
                "truncated": bool(data.get("truncated")),
            }
            flagged_rows.append(row)
            if args.show:
                print(
                    f"--- {r['html_url']}  [{v.claim.kind}] L{v.claim.line}\n    {v.claim.text[:200]}\n    => {v.evidence}"
                )
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text("".join(json.dumps(x) + "\n" for x in flagged_rows), encoding="utf-8")
    prs_flagged = sum(1 for x in per_pr if x["flagged"])
    print(
        json.dumps(
            {
                "split": args.split,
                "variant": args.variant,
                "prs": n_prs,
                "missing": missing,
                "claims": n_claims,
                "flagged_claims": len(flagged_rows),
                "prs_flagged": prs_flagged,
                "by_kind": kinds,
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
