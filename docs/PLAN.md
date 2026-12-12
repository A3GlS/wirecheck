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
- [~] B1 file discovery through git (honours .gitignore, includes untracked) with a walk fallback
- [~] B2 source-root detection (`src/`, `lib/`, repo root) and path → module name
- [~] B3 symbol lookup with a three-valued answer (yes / no / unknown)
- [~] B4 reverse references and importers
- [ ] B4b class table with project inheritance and member lookup (yes / no / unknown)
- [ ] B4c callee resolution: name / module attr / method → definition and parameter spec
- [~] B5 identifiers referenced from config files
- [~] B6 JSON parse cache keyed by content hash (never pickle)
- [ ] B7 unit tests

## C. Configuration
- [~] C1 `[tool.wirecheck]` and `.wirecheck.toml`
- [~] C2 default exclude, entry-point and test globs
- [~] C3 rule disable, severity override, `fail_on`, thresholds
- [ ] C4 unit tests

## D. Change detection
- [~] D1 base resolution (HEAD, explicit base, merge base)
- [~] D2 parse `git diff -U0 -M` into added lines, new, deleted and renamed files
- [~] D3 untracked files as new
- [~] D4 base source of each changed file
- [ ] D5 staged-only mode for pre-commit
- [ ] D5b removed / changed symbols and signatures between base and change
- [ ] D5c history miner: co-change rules from git log (ROSE-style support and confidence, skip commits > 30 files)
- [ ] D6 unit tests on real temporary git repos

## E. Dependency oracle
- [~] E1 declared dependencies: pyproject (PEP 621, Poetry, PDM, uv, dependency groups), requirements files, setup.cfg, setup.py, Pipfile, environment.yml
- [~] E2 import name ↔ distribution aliases
- [~] E3 stdlib / project / declared / installed classification
- [ ] E4 unit tests

## F. Convention miner
- [~] F1 naming style per kind
- [~] F2 import style, logging, bare except, docstrings, type hints, test pairing
- [~] F3 registration hubs
- [~] F4 markdown rendering for agents
- [ ] F5 unit tests

## G. Contract checks (24 rules)
- [~] G1 existence WC101–WC104 (written for the first design, renumber and test)
- [ ] G2 existence WC105 unknown-member
- [ ] G3 interface WC201 bad-call, WC202 broken-caller, WC203 dangling-reference
- [~] G4 wiring WC301–WC303, WC305–WC307 (written, renumber and test)
- [ ] G5 wiring WC304 co-change-missed
- [ ] G6 honesty WC401–WC404
- [~] G7 style WC501–WC507 (written, renumber; docstring and type-hint rules off by default)
- [~] G8 suppressions, severity overrides, ordering
- [ ] G9 one positive and one negative test per rule

## H. Reporters
- [ ] H1 text (grouped by file, hint per finding, summary)
- [ ] H2 JSON
- [ ] H3 SARIF 2.1.0
- [ ] H4 GitHub workflow annotations
- [ ] H5 Markdown (PR comment)
- [ ] H6 tests

## I. Context builder
- [ ] I1 module graph from imports and references
- [ ] I2 personalised PageRank seeded by changed files and task words
- [ ] I3 signature outlines under a token budget
- [ ] I4 `context` = contract card for the task (hubs, co-change partners, conventions) + map
- [ ] I5 tests

## J. CLI
- [ ] J1 `check` (base, staged, files, format, fail-on)
- [ ] J2 `context`, `map`, `conventions`, `explain <rule>`
- [ ] J3 exit codes and error messages
- [ ] J4 tests

## K. Integrations
- [ ] K1 Claude Code `Stop` hook with loop guard, and `PostToolUse` fast per-file check
- [ ] K2 `install claude` / `install git` (safe merge, never overwrite)
- [ ] K3 git pre-commit hook on staged changes
- [ ] K4 GitHub Action (`action.yml`) with SARIF upload
- [ ] K5 MCP stdio server: `check`, `context`, `conventions`, `find_symbol`
- [ ] K6 tests

## L. Evaluation
- [ ] L1 real agent PR study: Python PRs by Codex, Devin, Copilot, Cursor, Claude Code (AIDev + GitHub search); merged vs rejected flag rates; hand-labelled precision sample
- [ ] L2 false-alarm study: recent human commits of popular Python projects
- [ ] L2b regression fixtures: one small repo per rule in tests/
- [ ] L3 performance on a large repository
- [ ] L4 write results into README and RESEARCH.md

## M. Packaging and CI
- [ ] M1 pyproject (hatchling), entry point, Python 3.11–3.13
- [ ] M2 GitHub Actions: ruff, tests on 3 Python versions, self-check with wirecheck
- [ ] M3 LICENSE (MIT), CHANGELOG, CONTRIBUTING, issue templates

## N. Docs
- [x] N1 ARCHITECTURE.md
- [ ] N2 RESEARCH.md
- [ ] N3 README with demo, quick start, rule table, integrations, comparison

## O. Release (each needs your yes)
- [ ] O1 repo name
- [ ] O2 create the repo on GitHub (private first)
- [ ] O3 push
