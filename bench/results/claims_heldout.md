# Claim verification on agent PR descriptions: held-out result

Pre-registration: [`bench/claims/PREREG.md`](../claims/PREREG.md) (commit `13ebbb0`, before the
checker existed). Checker frozen at commit `d4c07c8`, run **once** on the held-out split.
Scripts: `bench/collect_pr_claims.py`, `bench/run_claims_study.py`.
Labels: [`labels_claims_heldout.csv`](labels_claims_heldout.csv).

> **The labels are drafts made on the tool's side. They are not independent.** Nothing below is
> validated until an independent person re-labels the flagged claims blind.

## Numbers

| | value |
| --- | --- |
| held-out PRs | 341 (0 missing) |
| checkable claims extracted | 429 |
| flagged claims (WC601/WC602) | 9, on 9 PRs: 2.6% [1.4, 4.9] |
| labelled `false` (the change does not contain what the report says) | 3 |
| labelled `true` (checker missed real evidence) | 0 |
| labelled `excluded` (not a claim about this change) | 6 |

**H1 (precision ≥ 0.80 with Wilson lower bound ≥ 0.65): not met.**
Lenient precision 3/3 = 1.00 [0.44, 1.00]: every judged flag was a real mismatch, but three are far too
few for the lower bound. Strict precision (excluded counted as wrong) 3/9 = 0.33 [0.12, 0.65].
The checker never called a true claim false; its errors were all sentences it should not have read as
claims.

**H2 (flagged claims vs rejection): no association.** Flagged: 4 rejected, 5 merged. Unflagged: 171
rejected, 161 merged. Fisher two-sided p = 0.74. As with the code findings, reviewers merged PRs whose
descriptions did not match the change.

**Per agent** (flagged PRs / held-out PRs): Claude Code 4/92, Copilot 3/93, Codex 1/68, Devin 1/46,
Cursor 0/42.

**Keyword baseline:** 817 flags on 202 of 341 PRs (59%). In a random sample of 20 of its flags (seed 7),
1 was a real mismatch (5% [1, 24]). The claim parsing is what makes the check usable at all.

**Ablations** (flags on held-out): no negation filter 10, no template handling 15, full 9.

**Draft recall:** not done yet. The pre-registered 40-PR recall audit is left for the independent
labeller, so recall is unknown.

## The three real mismatches
* Azure SDK for Python: the description says it introduced a `redteam_context()` context manager in
  `_user_agent.py`; neither the name nor the file is in the change (merged).
* gnome-keysign: "New files: `babel.cfg`"; no such file is added, but `MANIFEST.in` now includes it
  (rejected).
* agentready: lists `.plans/swe-bench-experiment-mvp.md` among the PR's documentation files; it is not in
  the change (merged).

## The six false alarms, and what changed after the run
Negated file bullet ("no changes"), a tool result ("`lint.py`: 0 errors"), a file inside an aside, a
"Recommended Test Plan" section, a local script the agent ran, and a class created and removed within
the PR's own commits. The first four are fixed after this run (regression test
`test_held_out_false_alarm_patterns_stay_silent`). **These fixes were made after seeing the held-out
data, so this split is no longer held out.** A confirmatory run needs new PRs (a later time window),
pre-registered the same way.
