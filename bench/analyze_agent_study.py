#!/usr/bin/env python3
"""Aggregate the agent pull-request study and export a hand-labelling sample.

Usage (from any directory outside the clones):
    python3 -I bench/analyze_agent_study.py [--results DIR] [--out report.md] [--csv sample.csv]
                                            [--sample 100] [--seed 2026]

Reports, per agent and overall (PRs whose wirecheck run succeeded):
  * % of PRs with >= 1 error-level finding, with a 95% Wilson interval;
  * mean findings per PR (all severities and errors only), with a 95% normal interval;
  * per rule family (WC1 existence, WC2 interface, WC3 wiring, WC4 honesty, WC5 style):
    % of PRs with >= 1 finding of that family, and % with >= 1 error of that family;
  * merged vs rejected: the error-flag rate in each group, the difference, a pooled
    two-proportion z-test and a two-sided Fisher exact test (no multiple-comparison
    correction: read the per-agent p-values as exploratory).
Also writes a CSV of a seeded random sample of error-level findings, stratified by
agent x outcome (columns: id, rule, message, url, label, notes, plus pr_url) for hand
labelling; url is a permalink to the flagged line at the PR head commit, and a
JSON summary next to the report.
"""

from __future__ import annotations

import argparse
import csv
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchlib as bl  # noqa: E402

FAMS = list(bl.FAMILIES.values())


def group_stats(rows: list[dict]) -> dict:
    ok = [r for r in rows if r["status"] == "ok"]
    n = len(ok)
    k_err = sum(1 for r in ok if bl.n_sev(r, "error") > 0)
    return {
        "n_manifest": len(rows),
        "n_ok": n,
        "n_error_runs": sum(1 for r in rows if r["status"] in ("error", "timeout")),
        "n_missing": sum(1 for r in rows if r["status"] == "missing"),
        "k_with_error": k_err,
        "p_with_error": k_err / n if n else None,
        "wilson": bl.wilson(k_err, n) if n else None,
        "mean_findings": bl.mean_ci([len(r["findings"]) for r in ok]) if n else None,
        "mean_errors": bl.mean_ci([bl.n_sev(r, "error") for r in ok]) if n else None,
        "family_any": {f: sum(1 for r in ok if bl.has_family(r, f)) for f in FAMS},
        "family_error": {f: sum(1 for r in ok if bl.has_family(r, f, "error")) for f in FAMS},
    }


def compare(merged: list[dict], rejected: list[dict], pred) -> dict:
    m = [r for r in merged if r["status"] == "ok"]
    j = [r for r in rejected if r["status"] == "ok"]
    k1, n1 = sum(1 for r in m if pred(r)), len(m)
    k2, n2 = sum(1 for r in j if pred(r)), len(j)
    z, pz = bl.two_proportion_z(k1, n1, k2, n2)
    pf = bl.fisher_exact(k1, n1 - k1, k2, n2 - k2) if n1 and n2 else float("nan")
    return {"k_merged": k1, "n_merged": n1, "k_rejected": k2, "n_rejected": n2, "z": z, "p_z": pz, "p_fisher": pf}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", type=Path, default=bl.BENCH_DIR / "data" / "agent_prs.jsonl")
    ap.add_argument("--results", type=Path, default=bl.EVAL_DATA / "results")
    ap.add_argument("--out", type=Path, default=bl.EVAL_DATA / "agent_study_report.md")
    ap.add_argument("--csv", type=Path, default=bl.EVAL_DATA / "agent_label_sample.csv")
    ap.add_argument("--sample", type=int, default=100)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--only-run", action="store_true", help="restrict to PRs that have a result file")
    args = ap.parse_args()

    rows = bl.load_results(bl.read_jsonl(args.manifest), args.results)
    if args.only_run:
        rows = [r for r in rows if r["status"] != "missing"]
    agents = sorted({r["agent"] for r in rows})
    groups = {a: [r for r in rows if r["agent"] == a] for a in agents}
    groups["ALL"] = rows
    summary: dict = {"fingerprints": sorted({r.get("wirecheck_fingerprint") or "" for r in rows} - {""})}
    out: list[str] = ["# wirecheck on AI-agent pull requests", ""]
    out.append(f"Manifest: `{args.manifest}` ({len(rows)} PRs); results: `{args.results}`.")
    out.append(f"wirecheck source fingerprint(s): {', '.join(summary['fingerprints']) or 'n/a'}")
    if len(summary["fingerprints"]) > 1:
        out.append("**Warning:** results from more than one wirecheck version are mixed; re-run with --force.")
    out.append("")

    # coverage
    cov = []
    for g, rs in groups.items():
        st = {}
        for r in rs:
            st[r["status"]] = st.get(r["status"], 0) + 1
        merged = sum(1 for r in rs if r["merged"])
        cov.append(
            [
                g,
                len(rs),
                merged,
                len(rs) - merged,
                st.get("ok", 0),
                st.get("error", 0),
                st.get("timeout", 0),
                st.get("missing", 0),
            ]
        )
    out += [
        "## Coverage",
        "",
        bl.md_table(["agent", "PRs", "merged", "rejected", "ok", "error", "timeout", "not run"], cov),
        "",
    ]

    # headline
    head = []
    for g, rs in groups.items():
        s = group_stats(rs)
        summary.setdefault("groups", {})[g] = s
        ok = [r for r in rs if r["status"] == "ok"]
        head.append(
            [
                g,
                s["n_ok"],
                bl.fmt_pct(s["k_with_error"], s["n_ok"]),
                bl.fmt_mean([len(r["findings"]) for r in ok]),
                bl.fmt_mean([bl.n_sev(r, "error") for r in ok]),
                f"{statistics.median([r['changed_files'] for r in ok]):.0f}" if ok else "n/a",
            ]
        )
    out += [
        "## PRs flagged",
        "",
        "Percentages are of PRs with a successful run; brackets are 95% Wilson (proportions) or normal (means) intervals.",
        "",
        bl.md_table(["agent", "n", ">=1 error finding", "findings / PR", "errors / PR", "median files"], head),
        "",
    ]

    # families
    fam_rows = []
    for g, rs in groups.items():
        n = sum(1 for r in rs if r["status"] == "ok")
        s = summary["groups"][g]
        fam_rows.append([g, n] + [f"{bl.fmt_pct(s['family_any'][f], n)}" for f in FAMS])
    out += [
        "## By rule family: % of PRs with >=1 finding (any severity)",
        "",
        bl.md_table(["agent", "n"] + FAMS, fam_rows),
        "",
    ]
    fam_rows = []
    for g, rs in groups.items():
        n = sum(1 for r in rs if r["status"] == "ok")
        s = summary["groups"][g]
        fam_rows.append([g, n] + [f"{bl.fmt_pct(s['family_error'][f], n)}" for f in FAMS])
    out += ["## By rule family: % of PRs with >=1 error", "", bl.md_table(["agent", "n"] + FAMS, fam_rows), ""]

    # rules
    ok_all = [r for r in rows if r["status"] == "ok"]
    rule_count: dict[str, list[int]] = {}
    for r in ok_all:
        seen = set()
        for f in r["findings"]:
            c = rule_count.setdefault(f["rule"], [0, 0, 0])
            c[0] += 1
            if f["severity"] == "error":
                c[1] += 1
            seen.add(f["rule"])
        for rule in seen:
            rule_count[rule][2] += 1
    rule_rows = [
        [rule, bl.family(rule), c[0], c[1], bl.fmt_pct(c[2], len(ok_all))]
        for rule, c in sorted(rule_count.items(), key=lambda x: -x[1][0])
    ]
    out += [
        "## By rule (all agents)",
        "",
        bl.md_table(["rule", "family", "findings", "errors", "% PRs flagged"], rule_rows or [["-", "-", 0, 0, "-"]]),
        "",
    ]
    summary["rules"] = rule_count

    # merged vs rejected
    cmp_rows = []
    for g, rs in groups.items():
        c = compare(
            [r for r in rs if r["merged"]], [r for r in rs if not r["merged"]], lambda r: bl.n_sev(r, "error") > 0
        )
        summary.setdefault("merged_vs_rejected", {})[g] = c
        diff = (
            f"{100 * (c['k_merged'] / c['n_merged'] - c['k_rejected'] / c['n_rejected']):+.1f} pp"
            if c["n_merged"] and c["n_rejected"]
            else "n/a"
        )
        cmp_rows.append(
            [
                g,
                bl.fmt_pct(c["k_merged"], c["n_merged"]),
                bl.fmt_pct(c["k_rejected"], c["n_rejected"]),
                diff,
                f"{c['z']:.2f}" if c["n_merged"] and c["n_rejected"] else "n/a",
                bl.fmt_p(c["p_z"]),
                bl.fmt_p(c["p_fisher"]),
            ]
        )
    out += [
        "## Merged vs rejected: % of PRs with >=1 error",
        "",
        bl.md_table(["agent", "merged", "rejected", "difference", "z", "p (z-test)", "p (Fisher)"], cmp_rows),
        "",
    ]
    fam_cmp = []
    merged_all = [r for r in rows if r["merged"]]
    rejected_all = [r for r in rows if not r["merged"]]
    for f in FAMS:
        c = compare(merged_all, rejected_all, lambda r, f=f: bl.has_family(r, f))
        fam_cmp.append(
            [
                f,
                bl.fmt_pct(c["k_merged"], c["n_merged"]),
                bl.fmt_pct(c["k_rejected"], c["n_rejected"]),
                bl.fmt_p(c["p_fisher"]),
            ]
        )
    out += [
        "## Merged vs rejected by family (all agents, any severity)",
        "",
        bl.md_table(["family", "merged", "rejected", "p (Fisher)"], fam_cmp),
        "",
        "Merged PRs are not necessarily correct and rejected PRs are not necessarily wrong; see bench/README.md (threats to validity).",
        "",
    ]
    mean_rows = []
    for g, rs in groups.items():
        m = [len(r["findings"]) for r in rs if r["status"] == "ok" and r["merged"]]
        j = [len(r["findings"]) for r in rs if r["status"] == "ok" and not r["merged"]]
        mean_rows.append([g, bl.fmt_mean(m), bl.fmt_mean(j)])
    out += ["## Findings per PR, merged vs rejected", "", bl.md_table(["agent", "merged", "rejected"], mean_rows), ""]

    errors = [r for r in rows if r["status"] in ("error", "timeout")]
    if errors:
        out += ["## Failed runs (first 20)", ""]
        out += [f"- {r['id']}: {r['status']}: {(r.get('error') or '')[:160]}" for r in errors[:20]]
        out.append("")

    # labelling sample
    sample = bl.stratified_finding_sample(
        [r for r in rows if r["status"] == "ok"],
        lambda r: (r["agent"], "merged" if r["merged"] else "rejected"),
        args.sample,
        args.seed,
    )
    args.csv.parent.mkdir(parents=True, exist_ok=True)
    with open(args.csv, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "rule", "message", "url", "label", "notes", "pr_url"])
        for i, s in enumerate(sample, 1):
            r, f = s["row"], s["finding"]
            w.writerow(
                [
                    f"{r['id']}#{i}",
                    f["rule"],
                    f["message"],
                    bl.blob_url(r["repo"], r["head_sha"], f["path"], f["line"]),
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


if __name__ == "__main__":
    raise SystemExit(main())
