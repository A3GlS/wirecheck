#!/usr/bin/env python3
"""False-alarm study: run wirecheck on recent human commits, then summarise.

Usage (from any directory outside the clones):
    python3 -I bench/run_human_study.py run     [--workers 3] [--timeout 600] [--limit N] [--repos psf/requests,...]
    python3 -I bench/run_human_study.py analyze [--out report.md] [--csv sample.csv]

``run``: for each commit in bench/data/human_commits.jsonl, check out the commit in a fresh
worktree of the repository's blobless clone and run (cwd = worktree)

    python3 -P -s -m wirecheck check --base <commit>^ --format json --no-cache

(PYTHONPATH = this repository's src/; WIRECHECK_CMD overrides the command, ``{base}`` is
substituted). Results go to $WIRECHECK_EVAL_DATA/results-human/<id>.json; resumable.

``analyze``: % of commits with >= 1 error-level finding (a false-alarm proxy: these are
reviewed, merged human commits, so most error findings should be false positives) with 95%
Wilson intervals, per repository and overall; error findings by rule and family; and a CSV
sample of error findings stratified by repository for hand labelling.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchlib as bl  # noqa: E402

MANIFEST = bl.BENCH_DIR / "data" / "human_commits.jsonl"


def items_from_manifest(path: Path) -> list[dict]:
    items = []
    for r in bl.read_jsonl(path):
        it = dict(r)
        it.update(head_sha=r["sha"], base_sha=r["parent"])
        items.append(it)
    return items


def cmd_run(args) -> int:
    items = items_from_manifest(args.manifest)
    if args.repos:
        keep = set(args.repos.split(","))
        items = [i for i in items if i["repo"] in keep]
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
    )
    print(json.dumps({"ran": counts, "results": str(args.results)}, indent=1))
    return 0


def cmd_analyze(args) -> int:
    rows = bl.load_results(items_from_manifest(args.manifest), args.results)
    if args.only_run:
        rows = [r for r in rows if r["status"] != "missing"]
    repos = sorted({r["repo"] for r in rows})
    out = ["# wirecheck false-alarm study on human commits", ""]
    fps = sorted({r.get("wirecheck_fingerprint") or "" for r in rows} - {""})
    out += [
        f"Manifest: `{args.manifest}` ({len(rows)} commits); wirecheck fingerprint(s): {', '.join(fps) or 'n/a'}",
        "",
    ]
    if len(fps) > 1:
        out += ["**Warning:** results from more than one wirecheck version are mixed; re-run with --force.", ""]
    table = []
    summary: dict = {"fingerprints": fps, "repos": {}}
    for g in repos + ["ALL"]:
        rs = rows if g == "ALL" else [r for r in rows if r["repo"] == g]
        ok = [r for r in rs if r["status"] == "ok"]
        k = sum(1 for r in ok if bl.n_sev(r, "error") > 0)
        kw = sum(1 for r in ok if r["findings"])
        src_ok = [r for r in ok if r.get("source_py_files")]
        ks = sum(1 for r in src_ok if bl.n_sev(r, "error") > 0)
        st = {}
        for r in rs:
            st[r["status"]] = st.get(r["status"], 0) + 1
        summary["repos"][g] = {"status": st, "k_error": k, "n_ok": len(ok), "k_any": kw}
        table.append(
            [
                g,
                len(rs),
                st.get("ok", 0),
                st.get("error", 0) + st.get("timeout", 0),
                st.get("missing", 0),
                bl.fmt_pct(k, len(ok)),
                bl.fmt_pct(ks, len(src_ok)),
                bl.fmt_pct(kw, len(ok)),
                bl.fmt_mean([len(r["findings"]) for r in ok]),
            ]
        )
    out += [
        "## Commits flagged",
        "",
        bl.md_table(
            [
                "repo",
                "commits",
                "ok",
                "failed",
                "not run",
                ">=1 error (false-alarm proxy)",
                ">=1 error, commits touching non-test .py",
                ">=1 finding (any)",
                "findings / commit",
            ],
            table,
        ),
        "",
    ]
    ok_all = [r for r in rows if r["status"] == "ok"]
    rule_stats: dict[str, list[int]] = {}
    for r in ok_all:
        seen_err = set()
        for f in r["findings"]:
            c = rule_stats.setdefault(f["rule"], [0, 0, 0])
            c[0] += 1
            if f["severity"] == "error":
                c[1] += 1
                seen_err.add(f["rule"])
        for rule in seen_err:
            rule_stats[rule][2] += 1
    rule_rows = [
        [rule, bl.family(rule), c[0], c[1], bl.fmt_pct(c[2], len(ok_all))]
        for rule, c in sorted(rule_stats.items(), key=lambda x: (-x[1][1], -x[1][0]))
    ]
    out += [
        "## By rule",
        "",
        bl.md_table(
            ["rule", "family", "findings", "errors", "% commits with this error"], rule_rows or [["-", "-", 0, 0, "-"]]
        ),
        "",
    ]
    fam_rows = []
    for fam in bl.FAMILIES.values():
        k = sum(1 for r in ok_all if bl.has_family(r, fam, "error"))
        fam_rows.append([fam, bl.fmt_pct(k, len(ok_all))])
    out += ["## By family: % of commits with >=1 error", "", bl.md_table(["family", "% commits"], fam_rows), ""]
    summary["rules"] = rule_stats
    failed = [r for r in rows if r["status"] in ("error", "timeout")]
    if failed:
        out += (
            ["## Failed runs (first 20)", ""]
            + [f"- {r['id']}: {r['status']}: {(r.get('error') or '')[:160]}" for r in failed[:20]]
            + [""]
        )

    sample = bl.stratified_finding_sample(ok_all, lambda r: r["repo"], args.sample, args.seed)
    args.csv.parent.mkdir(parents=True, exist_ok=True)
    with open(args.csv, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "rule", "message", "url", "label", "notes", "commit_url"])
        for i, s in enumerate(sample, 1):
            r, f = s["row"], s["finding"]
            w.writerow(
                [
                    f"{r['id']}#{i}",
                    f["rule"],
                    f["message"],
                    bl.blob_url(r["repo"], r["sha"], f["path"], f["line"]),
                    "",
                    "",
                    r["html_url"],
                ]
            )
    out += [f"Labelling sample: {len(sample)} error-level findings written to `{args.csv}` (seed {args.seed}).", ""]
    text = "\n".join(out)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text)
    bl.write_json_atomic(args.out.with_suffix(".json"), summary)
    print(text)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("--workers", type=int, default=3)
    run.add_argument("--timeout", type=int, default=600)
    run.add_argument("--limit", type=int, default=0)
    run.add_argument("--seed", type=int, default=1)
    run.add_argument("--repos", default="")
    run.add_argument("--retry-errors", action="store_true")
    run.add_argument("--force", action="store_true")
    an = sub.add_parser("analyze")
    an.add_argument("--out", type=Path, default=bl.EVAL_DATA / "human_study_report.md")
    an.add_argument("--csv", type=Path, default=bl.EVAL_DATA / "human_label_sample.csv")
    an.add_argument("--sample", type=int, default=100)
    an.add_argument("--seed", type=int, default=2026)
    an.add_argument("--only-run", action="store_true")
    for p in (run, an):
        p.add_argument("--manifest", type=Path, default=MANIFEST)
        p.add_argument("--results", type=Path, default=bl.EVAL_DATA / "results-human")
    args = ap.parse_args()
    return cmd_run(args) if args.cmd == "run" else cmd_analyze(args)


if __name__ == "__main__":
    raise SystemExit(main())
