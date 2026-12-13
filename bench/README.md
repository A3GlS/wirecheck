# wirecheck evaluation (`bench/`)

This directory holds the scripts and small data manifests for the evaluation described in
`docs/ARCHITECTURE.md`, section "L. Evaluation":

1. **Agent pull requests.** Run wirecheck on closed pull requests written by five AI coding
   agents (GitHub Copilot coding agent, Devin, OpenAI Codex, Claude Code, Cursor) on public
   Python repositories, and compare how often merged and rejected PRs are flagged.
2. **False alarms on human commits.** Run wirecheck on recent, reviewed, human-written
   commits of popular pure-Python projects. Almost all of these changes are fine, so the
   share of commits with an error-level finding is a false-alarm proxy.
3. Hand labelling: both studies export a seeded, stratified CSV sample of error-level
   findings for precision labelling.

(Speed on a large repository, item 3 of section L, is not covered here yet.)

Everything is Python standard library plus the `git` and `gh` command-line tools. Large
data (clones, raw results, reports) lives outside the repository, under
`$WIRECHECK_EVAL_DATA` (default `~/wirecheck-eval-data`); only the manifests in
`bench/data/` are meant to be committed.

## Files

| File | Purpose |
| --- | --- |
| `benchlib.py` | Shared code: GitHub search with caching and rate limiting, repository metadata, git helpers, the resumable runner, statistics (Wilson, two-proportion z, Fisher exact), CSV sampling. |
| `collect_agent_prs.py` | Builds `data/agent_prs.jsonl`. |
| `run_agent_study.py` | Runs wirecheck on every PR in the manifest; one JSON result per PR. |
| `analyze_agent_study.py` | Report (Markdown + JSON) and the labelling CSV for the agent study. |
| `collect_human_commits.py` | Builds `data/human_commits.jsonl`. |
| `run_human_study.py` | `run` and `analyze` for the human-commit study. |
| `data/agent_prs.jsonl` | One closed agent PR per line: `id, repo, number, agent, identity, author, merged, base_ref, base_method, base_sha, head_sha, created_at, closed_at, changed_files, py_files, source_py_files, stars, html_url`. |
| `data/human_commits.jsonl` | One commit per line: `id, repo, branch, sha, parent, committed_at, changed_files, py_files, source_py_files, html_url`. No author names or e-mail addresses. |

## Reproducing

Run every script from a directory outside the clones, with `python3 -I` (isolated mode),
and pass paths as arguments. `gh` must be authenticated.

```sh
cd /tmp
# 1. data (resumable; GitHub responses are cached under $WIRECHECK_EVAL_DATA/cache)
python3 -I /path/to/wirecheck/bench/collect_agent_prs.py --target 60 --max-pages 40
python3 -I /path/to/wirecheck/bench/collect_human_commits.py --per-repo 100

# 2. runs (resumable; --retry-errors re-runs failures, --force re-runs everything)
python3 -I /path/to/wirecheck/bench/run_agent_study.py --workers 3 --timeout 600
python3 -I /path/to/wirecheck/bench/run_human_study.py run --workers 3 --timeout 600

# 3. analysis
python3 -I /path/to/wirecheck/bench/analyze_agent_study.py      # report + agent_label_sample.csv
python3 -I /path/to/wirecheck/bench/run_human_study.py analyze  # report + human_label_sample.csv
```

A small slice: `run_agent_study.py --limit 10 --seed 1` and `run_human_study.py run --limit 10`;
then add `--only-run` to the analysis commands.

To test the plumbing without the engine, point the runner at a stub (`{base}` is
substituted):

```sh
export WIRECHECK_CMD="python3 -I -c 'import json; print(json.dumps({\"findings\": []}))'"
```

The real command, run with the worktree as the current directory, is

```
python3 -P -s -m wirecheck check --base <base> --format json --no-cache
```

with `PYTHONPATH=<repo>/src`. Every result records a fingerprint of the wirecheck sources
(`wirecheck_fingerprint`), so results from different engine versions are never mixed
silently: re-run with `--force` after changing the engine.

### Safety

Cloned repositories and PR contents are untrusted data. Nothing from them is installed,
imported or executed:

* each repository is a blobless bare clone in its own new directory
  (`clones/<owner>__<repo>`), checked out into throw-away detached worktrees
  (`worktrees/<id>`) that are deleted after each run;
* git runs with `core.hooksPath=/dev/null`, `protocol.file.allow=never`, no system config,
  `GIT_LFS_SKIP_SMUDGE=1`, and never recurses into submodules;
* wirecheck parses files and never imports them; it is started with `-P` (no current
  directory on `sys.path`, so a planted `json.py` or `wirecheck/` in a worktree cannot
  shadow anything), `-s`, and a scrubbed `PYTHON*` environment;
* the scripts themselves run with `python3 -I` and add only their own directory to
  `sys.path`.

## Methodology: agent pull requests

### Reference dataset

The reference dataset for agent PRs is **AIDev** (Hao Li et al., "The Rise of AI Teammates
in Software Engineering (SE) 3.0: How Autonomous Coding Agents Are Reshaping Software
Engineering", arXiv:2507.15003; and the follow-up AIDev paper arXiv:2602.09185;
dataset <https://huggingface.co/datasets/hao-li/AIDev>, CC-BY-4.0, about 7.6M agent PRs).
huggingface.co was not reachable from the machine that built this sample, so the sample is
drawn from GitHub search instead, for the same five agents AIDev covers. With access to the
dataset, the natural replication is to take the AIDev rows for Python repositories with at
least 50 stars and feed them through the same runner (the manifest needs only `repo`,
`number`, `agent`, `merged`, `base_sha`, `head_sha`).

### Agent identification

Each identity was checked against live search results on 2026-12-12 (counts are for
`is:pr is:closed language:python created:2025-01-01..2026-12-31` plus the qualifier):

| Agent | Search qualifier | Hits | Identity rule applied to every candidate |
| --- | --- | ---: | --- |
| GitHub Copilot coding agent | `author:app/copilot-swe-agent` | 368,673 | author login is `Copilot` (the app's PRs show this login; `author:Copilot` is rejected by the search API) |
| Devin | `author:app/devin-ai-integration` | 75,051 | author login is `devin-ai-integration[bot]` |
| OpenAI Codex | `head:codex/` | 2,329,293 | Codex PRs are opened under the user's own account from a `codex/...` branch: head branch matched by the `head:codex/` search qualifier **and** the body links `chatgpt.com/codex` (the task link Codex adds). Many `codex/` branches without the link are excluded. |
| Claude Code | `author:app/claude` | 16,962 | author login is `claude[bot]` (Claude Code GitHub Action) |
|  | `"Generated with Claude Code" in:body` | 6,029,267 | body carries the Claude Code footer, regex `Generated with \[?Claude Code` (full-text search is loose, so the footer is re-checked) |
| Cursor | `author:app/cursor` | 18,164 | author login is `cursor[bot]` |
|  | `head:cursor/` | 320,807 | head branch `cursor/...` **and** the body links `cursor.com/agents?id=` or `cursor.com/background-agent` (the "Open in Cursor / Open in Web" badges of background agents). A Cursor Bugbot summary alone does not count: Bugbot reviews PRs it did not write. |

A PR that satisfies the rules of more than one agent (for example a `codex/` branch with a
Claude Code footer) is dropped as ambiguous. The head-branch part of the Codex and Cursor
rules relies on GitHub's `head:` qualifier; the PR's branch name itself is not re-read.

### Sampling

For each agent and each outcome (merged / closed without merging):

```
is:pr is:public is:closed is:merged|is:unmerged language:python <agent qualifier> created:<day>
```

with `sort=created` in a random direction, page 1 (up to 100 PRs), for days drawn at
random (seeded, `--seed 7`) from 2025-01-01 to the day before collection. Agents with two
qualifiers alternate between them. Each bucket stops at `--target` PRs (60) or after
`--max-pages` search pages (40). Candidates are kept when:

* the identity rule above holds;
* the repository is public, not a fork, has primary language Python and at least 50 stars,
  and is at most ~3 GB (GitHub `size`; larger repositories are skipped to bound disk use);
* at most 2 PRs per repository per bucket (so one busy repository cannot dominate);
* the PR changes between 1 and 40 files, at least one `.py` file, and at least one `.py`
  file that is neither a test (`tests/`, `test_*.py`, `*_test.py`, `conftest.py`) nor
  documentation/example code (`docs/`, `examples/`): PRs touching only docs/tests are out.

**Data access.** On the collection machine the repository-scoped REST endpoints
(`repos/...`, `repos/.../pulls/...`) were not available, so everything after search is
done with search and git only:

* repository metadata (stars, language, fork, default branch, size) comes from
  `search/repositories` with up to 40 `repo:owner/name` qualifiers per query (they are
  OR-ed); a repository missing from the answer (deleted, renamed, private) is skipped;
* the head commit is fetched from `refs/pull/<n>/head`;
* the base is reconstructed: candidate target branches are the default branch plus
  `main, master, develop, dev, development, staging, next, trunk` when present. If the
  head is contained in a target (merged with a merge commit), the base is
  `merge-base(M^1, head)` for the merge commit `M` whose second parent is the head;
  otherwise (squash or rebase merge, or never merged) the base is the merge-base of the
  head with the target that has the fewest commits not in it (GitHub's three-dot diff).
  `base_method` in the manifest records which case applied; PRs whose base cannot be
  reconstructed are dropped;
* changed files are `git diff --name-only --no-renames base head` (a rename counts as a
  delete plus an add).

The runner uses `merge-base(base_sha, head_sha)` as the base, which equals `base_sha` for
manifests built this way, and also works for manifests that carry the PR API's `base.sha`.

### Measures (`analyze_agent_study.py`)

Over PRs whose run succeeded: share of PRs with at least one error-level finding (95%
Wilson interval); mean findings and mean error findings per PR (95% normal interval);
per rule family (WC1 existence, WC2 interface, WC3 wiring, WC4 honesty, WC5 style) the
share of PRs with any finding and with an error; a per-rule table; merged vs rejected per
agent and overall with the difference, a pooled two-proportion z-test and a two-sided
Fisher exact test. The many per-agent and per-family tests are not corrected for
multiple comparisons; treat them as exploratory and the overall comparison as primary.
Failed runs and timeouts are reported, not dropped silently.

**Labelling sample.** `agent_label_sample.csv` holds 100 error-level findings (seed 2026),
stratified by agent x outcome with equal shares (shortfalls redistributed), drawn
round-robin across PRs inside a stratum so a single noisy PR cannot dominate. Columns:
`id, rule, message, url, label, notes` plus `pr_url`; `url` is a permalink to the flagged
line at the PR head. Suggested labels: `tp` (real problem), `fp` (false alarm),
`unclear`.

## Methodology: human commits

Projects (all verified as primary language Python through `search/repositories`):
`psf/requests`, `pallets/flask`, `pallets/click`, `encode/httpx`, `fastapi/fastapi`
(formerly `tiangolo/fastapi`), `pydantic/pydantic`, `django/django`,
`python-poetry/poetry`.

For each, walking the default branch newest first, the first 100 commits that are not
merges (exactly one parent), not by a bot (`[bot]` in the author or committer name/e-mail,
dependabot, pre-commit-ci, renovate, github-actions, weblate, Copilot, Devin, Cursor agent
and similar), carry no AI-agent marker in the message (Claude Code footer or
`Co-Authored-By: Claude`, Copilot/Cursor/Codex/Devin co-authors or links), and touch at
least one `.py` file. Each commit is checked out and wirecheck runs with
`--base <commit>^`. The analysis reports the share of commits with at least one error
(Wilson interval) per project and overall, also restricted to commits that touch non-test
`.py` files, the error findings by rule and family, and a labelling CSV (100 error
findings, stratified by project).

**Tuning and held-out sets.** 240 of the 800 commits (`run --seed 1 --limit 240`) were used
while fixing false alarms. The other 560 are in `data/human_heldout.jsonl`; 240 of them
(`run --manifest bench/data/human_heldout.jsonl --seed 2 --limit 240`) were run once, and
their numbers are reported as measured, before any fix for what they found.

**Published results** are in [`results/`](results/README.md): the reports for both studies
and the hand labels for every error finding.

## Threats to validity

* **Merged is not correct, rejected is not wrong.** Merged PRs can still contain
  hallucinated or dead code, and many agent PRs are closed for reasons unrelated to the
  code: duplicates, superseded work, abandoned experiments, the maintainer redoing the
  change by hand, or no reason at all. arXiv:2602.04226 finds that most rejections of agent
  PRs come without an explanation. A flag-rate gap between merged and rejected PRs is
  therefore weak, indirect evidence; the hand-labelled precision sample is the primary
  measure of whether findings are real.
* **Search selection bias.** GitHub search caps results, ranks them in undocumented ways,
  and its `language:` qualifier reflects the repository's current primary language. Each
  sampled day contributes at most one page (100 PRs), so a PR on a busy day is less likely
  to be drawn than one on a quiet day; and the star, size and per-repository filters skew toward
  established projects. The sample is not representative of all agent PRs (most of which
  land in small, personal repositories).
* **Agent identification errors.** Identities rest on author logins, branch prefixes and
  body footers. Humans can reuse a `codex/` or `cursor/` branch name or paste a footer;
  agents can be used without leaving any trace (for example Claude Code or Cursor run
  locally and pushed by a human), and agent behaviour changes across versions within
  2025-2026. Human edits on top of an agent's commits are attributed to the agent.
* **Reconstructed bases.** Without the PR API the target branch is guessed; a PR against
  an unusual branch, or a merged PR whose merge commit cannot be found, is dropped or
  diffed against the wrong base (inflating the changed-file count, so most such PRs fall
  out through the 40-file limit). Repositories renamed or deleted since are lost.
  Merged PRs whose head is gone or rewritten cannot be fetched.
* **Size confounding.** Larger changes have more chances to trigger a finding; merged and
  rejected PRs differ in size. The report shows median changed files per group; compare
  like with like before drawing conclusions.
* **Human commits are not all human.** AI assistance is only detectable when it leaves a
  marker; unmarked AI-assisted commits are counted as human. Projects differ in commit
  granularity (django commits are squashed PRs; flask and requests have older, smaller
  commits; some projects' last 100 Python commits span years). Several projects use merge
  commits, so their non-merge commits are individual commits of a PR that a check on the
  whole PR might see differently.
* **Engine version.** The engine was under active development when this sample was
  collected; compare only results with the same `wirecheck_fingerprint`.
