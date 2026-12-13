# wirecheck build plan (top-down)

Level 0: **wirecheck** = a deterministic gate plus a small context builder that keeps AI
coding agents grounded in, wired into, and consistent with a Python codebase.

Status marks: [x] done and tested · [~] code written, not yet tested · [ ] not started

## A. Data model and parser
- [x] A1 `Symbol`, `Module`, `ImportRef`, `Finding`, `Severity` dataclasses
- [x] A2 relative-import resolution (`from ..x import y`)
- [x] A3 definitions: functions, classes, methods, constants, with spans and decorators
- [x] A4 structural body fingerprint (identifiers and constants normalised)
- [x] A5 imports with `try:` and `TYPE_CHECKING` flags
- [x] A6 names read, names bound (module-wide and module-level), attribute reads
- [x] A7 string identifiers and `getattr(obj, "x")` dynamic references
- [x] A8 style facts: `print`, logging, bare `except`, `__main__` guard, dynamic imports
- [x] A9 inline suppressions `# wirecheck: ignore[...]`
- [x] A10 unit tests for A1–A9 (17 tests; whole CPython stdlib parsed: 591 files, 0 crashes)
- [x] A11 parameter spec per function (for call checking)
- [x] A12 class members: methods, class attributes, annotated fields, `self.x` assignments, unknowability flags
- [x] A13 call sites with argument shape
- [x] A14 local type inference for receivers (self, annotations, constructor assignments, self.attr types)
- [x] A15 honesty facts: stub bodies, give-up markers, test skips, assertion counts, test special-casing
- [x] A16 unit tests for A11–A15 (44 tests; stdlib re-parsed: 591 files, 0 crashes, 2,380 classes, 25,325 typed member accesses)

## B. Project index
- [x] B1 file discovery through git (honours .gitignore, includes untracked) with a walk fallback
- [x] B2 source-root detection (`src/`, `lib/`, repo root) and path → module name
- [x] B3 symbol lookup with a three-valued answer (yes / no / unknown)
- [x] B4 reverse references and importers
- [x] B4b class table with project inheritance and member lookup (yes / no / unknown)
- [x] B4c callee resolution: name / module attr / method → definition and parameter spec
- [x] B5 identifiers referenced from config files
- [x] B6 JSON parse cache keyed by content hash (never pickle)
- [x] B7 unit tests

## C. Configuration
- [x] C1 `[tool.wirecheck]` and `.wirecheck.toml`
- [x] C2 default exclude, entry-point and test globs
- [x] C3 rule disable, severity override, `fail_on`, thresholds
- [x] C4 unit tests

## D. Change detection
- [x] D1 base resolution (HEAD, explicit base, merge base)
- [x] D2 parse `git diff -U0 -M` into added lines, new, deleted and renamed files
- [x] D3 untracked files as new
- [x] D4 base source of each changed file
- [x] D5 staged-only mode for pre-commit
- [x] D5b removed / changed symbols and signatures between base and change
- [x] D5c history miner: co-change rules from git log (ROSE-style support and confidence, skip commits > 30 files)
- [x] D6 unit tests on real temporary git repos

## E. Dependency oracle
- [x] E1 declared dependencies: pyproject (PEP 621, Poetry, PDM, uv, dependency groups), requirements files, setup.cfg, setup.py, Pipfile, environment.yml
- [x] E2 import name ↔ distribution aliases
- [x] E3 stdlib / project / declared / installed classification
- [x] E4 unit tests

## F. Convention miner
- [x] F1 naming style per kind
- [x] F2 import style, logging, bare except, docstrings, type hints, test pairing
- [x] F3 registration hubs
- [x] F4 markdown rendering for agents
- [x] F5 unit tests

## G. Contract checks (24 rules)
- [x] G1 existence WC101–WC104 (written for the first design, renumber and test)
- [x] G2 existence WC105 unknown-member
- [x] G3 interface WC201 bad-call, WC202 broken-caller, WC203 dangling-reference
- [x] G4 wiring WC301–WC303, WC305–WC307 (written, renumber and test)
- [x] G5 wiring WC304 co-change-missed
- [x] G6 honesty WC401–WC404
- [x] G7 style WC501–WC507 (written, renumber; docstring and type-hint rules off by default)
- [x] G8 suppressions, severity overrides, ordering
- [x] G9 one positive and one negative test per rule

## H. Reporters
- [x] H1 text (grouped by file, hint per finding, summary)
- [x] H2 JSON
- [x] H3 SARIF 2.1.0
- [x] H4 GitHub workflow annotations
- [x] H5 Markdown (PR comment)
- [x] H6 tests

## I. Context builder
- [x] I1 module graph from imports and references
- [x] I2 personalised PageRank seeded by changed files and task words
- [x] I3 signature outlines under a token budget
- [x] I4 `context` = contract card for the task (hubs, co-change partners, conventions) + map
- [x] I5 tests

## J. CLI
- [x] J1 `check` (base, staged, files, format, fail-on)
- [x] J2 `context`, `map`, `conventions`, `explain <rule>`
- [x] J3 exit codes and error messages
- [x] J4 tests

## K. Integrations
- [x] K1 Claude Code `Stop` hook with loop guard, and `PostToolUse` fast per-file check
- [x] K2 `install claude` / `install git` (safe merge, never overwrite)
- [x] K3 git pre-commit hook on staged changes
- [x] K4 GitHub Action (`action.yml`) with SARIF upload
- [x] K5 MCP stdio server: `check`, `context`, `conventions`, `find_symbol`
- [x] K6 tests

## L. Evaluation
- [x] L1 real agent PR study: Python PRs by Codex, Devin, Copilot, Cursor, Claude Code (AIDev + GitHub search); merged vs rejected flag rates; hand-labelled precision sample
- [x] L2 false-alarm study: recent human commits of popular Python projects
- [x] L2b regression fixtures: one small repo per rule in tests/
- [x] L3 performance on a large repository
- [x] L4 write results into README and RESEARCH.md

## M. Packaging and CI
- [x] M1 pyproject (hatchling), entry point, Python 3.11–3.13
- [x] M2 GitHub Actions: ruff, tests on 3 Python versions, self-check with wirecheck
- [x] M3 LICENSE (MIT), CHANGELOG, CONTRIBUTING, issue templates

## N. Docs
- [x] N1 ARCHITECTURE.md
- [x] N2 RESEARCH.md
- [x] N3 README with demo, quick start, rule table, integrations, comparison

## O. Release (each needs your yes)
- [x] O1 repo name
- [x] O2 create the repo on GitHub (private first)
- [ ] O3 push (waiting on your yes)
