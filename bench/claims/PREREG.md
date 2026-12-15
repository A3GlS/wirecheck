# Pre-registration: claim verification (WC6xx) on real agent pull requests

Written and committed **before** the claim checker was built and before any held-out
description was read. If this file changes after the held-out run, the git history shows it.

## Question
Coding agents end their work with a report: a PR description or a final chat message
("Added tests for X, updated the README, all tests pass"). Do those reports describe the
change that was actually made, and can a deterministic checker find the reports that do not?

## Data
* The 448 closed agent PRs of `bench/data/agent_prs.jsonl` (Claude Code, Codex, Copilot,
  Cursor, Devin), with their descriptions and per-file patches from the GitHub API, collected
  by `bench/collect_pr_claims.py`.
* **Split, fixed now:** a PR is in the *development* set when
  `int(sha256(id).hexdigest()[:8], 16) % 4 == 0` (about 25%), otherwise in the *held-out* set.
  Rules are written and tuned on development PRs only. Held-out descriptions are not read
  until the frozen checker has been run on them once.
* The checker version used for the held-out run is recorded by commit hash in the report.

## What is measured
A *flagged claim* is a WC601 (unbacked) or WC602 (contradicted) finding on a PR description.
On PR descriptions only diff evidence exists, so the claims judged are: tests added (and how
many), docs/README/CHANGELOG/docstrings updated, a named file added/changed/removed, a named
symbol added/removed/renamed. "All tests pass" and "no breaking changes" need a transcript or
a full checkout and are not part of this evaluation.

**Label of a flagged claim** (judged from the description and the PR's files on GitHub):
* `false`: the change does not contain what the sentence says it contains.
* `true`: it does (the checker missed the evidence).
* `excluded`: the sentence is not a claim about this change (template text, a plan, a quote),
  or the patch is truncated so the evidence cannot be seen. Excluded labels are counted and
  reported, and they also count against precision in a second, stricter figure.

## Hypotheses and success criteria
* **H1 (precision).** On held-out PRs, the share of flagged claims labelled `false` among
  those labelled `true` or `false` is at least **0.80**, with a 95% Wilson lower bound of at
  least **0.65**. Strict figure (excluded counted as wrong) is reported next to it.
* **H2 (does it matter?).** Among held-out PRs, having at least one flagged claim is
  associated with the PR being rejected (closed unmerged). Fisher exact test, two-sided,
  alpha 0.05. No direction is promised; the result is reported either way.
* **Descriptive.** Share of held-out PRs with at least one flagged claim, overall and per
  agent, with Wilson intervals.
* **Draft recall.** 40 random held-out PRs (seed 7): every checkable claim in the description
  is listed by hand and judged; recall = flagged false claims / all false claims found.

## Baseline and ablations (same held-out PRs, same labels)
* **Keyword baseline:** flag "test(s)" mentioned with no test file in the diff; "README/docs"
  mentioned with no doc file; any backticked identifier that appears in no added line.
  No negation, checkbox, section or clause handling.
* **Ablation A:** checker without the negation/modal filter.
* **Ablation B:** checker without the template handling (unchecked boxes, plan/problem sections).

## Honest limits, stated in advance
* The labels are drafts made by the tool's author side (Claude, for Naman). They are not
  independent. The report says so, and the held-out flagged claims are exported with links so
  that an independent person can re-label them blind; until then nothing here is "validated".
* Patches from the API miss very large files; such PRs are marked `truncated`.
* A failed hypothesis is reported as failed. Criteria are not moved after the run.
