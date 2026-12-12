# wirecheck architecture

wirecheck has two jobs, matching the two moments where a coding agent goes wrong on a
large codebase:

1. **Before it writes** (`wirecheck context`): hand the agent a small, focused picture of
   the repository and the conventions it must follow, instead of a long dump of files.
2. **After it writes** (`wirecheck check`): verify the agent's change against the real
   project, and refuse "done" while the change uses things that do not exist, adds code
   nothing calls, or breaks the project's own patterns.

The gate is the core. The context command is deliberately small, because large
retrieval tools already exist; what does not exist is an independent check that the new
code is *grounded* in the project and *wired* into it.

Research behind each decision is in [RESEARCH.md](RESEARCH.md).

## Design principles

| Principle | Why |
| --- | --- |
| Deterministic, no LLM in the loop | LLM judges are weak verifiers of agent claims (AUROC at most 0.65 in arXiv 2606.09863). A static check gives the same answer every time and can be trusted as a gate. |
| Judge the diff, not the whole repo | Legacy code has legacy problems. Agents need feedback on what *they* just did. Every finding is anchored to an added line or a new symbol. |
| Learn conventions from the repo itself | "Slop" is code that does not look like the rest of the project. Rules are mined from the codebase with a support count and a confidence, never imposed. |
| Precision over recall | A gate that cries wolf gets switched off. When a fact cannot be known statically (star imports, `__getattr__`, dynamic imports, decorators that register), the check stays silent. |
| Zero runtime dependencies | Python standard library only (`ast`, `tomllib`, `subprocess`). Installs anywhere an agent runs, works offline, never executes project code. |
| One engine, many front ends | CLI, git pre-commit hook, Claude Code `Stop` hook, GitHub Action (with SARIF), and an MCP server all call the same engine. |

## Pipeline

```
            ┌──────────────┐     ┌───────────────┐     ┌──────────────────┐
 git repo ─►│ 1. discover  │────►│ 2. parse (ast)│────►│ 3. project index │
            │ files, roots │     │ per module    │     │ symbols, imports,│
            └──────────────┘     └───────────────┘     │ references       │
                                                       └────────┬─────────┘
            ┌──────────────┐     ┌───────────────┐              │
 git diff ─►│ 4. changeset │────►│ 5. base index │              │
            │ added lines  │     │ (files @ base)│              │
            └──────┬───────┘     └───────┬───────┘              │
                   │                     │                      ▼
                   │                     │            ┌──────────────────┐
                   │                     │            │ 6. convention    │
                   │                     │            │ miner            │
                   ▼                     ▼            └────────┬─────────┘
            ┌──────────────────────────────────────────────────▼─────────┐
            │ 7. checks: grounding (WC1xx) · wiring (WC2xx) ·             │
            │           duplication (WC3xx) · conventions (WC4xx)        │
            └────────────────────────────┬───────────────────────────────┘
                                         ▼
            ┌────────────────────────────────────────────────────────────┐
            │ 8. suppressions + config → report: text · json · sarif ·   │
            │    github annotations · markdown · Claude Code hook JSON   │
            └────────────────────────────────────────────────────────────┘
```

### 1. Discovery (`index.list_files`, `detect_source_roots`)
* Uses `git ls-files --cached --others --exclude-standard`, so `.gitignore` is honoured
  and untracked new files are included. Falls back to a filesystem walk outside git.
* Source roots are auto-detected (`src/`, `lib/`, `python/`, then the repo root) or set
  in config. They decide how a path maps to a dotted module name.

### 2. Parsing (`pyparse.parse_module`)
One `ast` pass per file records:
* definitions: functions, classes, methods, module constants, with line spans,
  decorators, base classes, signatures, docstring and type-hint presence;
* a **structural fingerprint** of every function body: identifiers and constants are
  normalised away and the AST dump is hashed, so a renamed copy of an existing helper
  hashes the same;
* imports (absolute and resolved relative), with flags for `try:` blocks (optional
  dependencies) and `if TYPE_CHECKING:`;
* every name read, every attribute read on a local name (`module.attr`), every name bound
  anywhere and at module level;
* identifiers inside string literals and `getattr(obj, "name")` calls (dynamic dispatch);
* style facts: `print` calls, use of `logging`, bare `except:`;
* inline suppressions: `# wirecheck: ignore` or `# wirecheck: ignore[WC201]`.

### 3. Project index (`index.ProjectIndex`)
* `modules`: dotted name → module facts; `top_packages`: what counts as "project code".
* `module_defines(mod, name)` answers True / False / **unknown** (star import,
  module `__getattr__`, parse error). Unknown never produces a finding.
* `referencing_modules(name)` and `importers_of(module)` are the reverse edges used by
  the wiring checks.
* Identifiers named in config files (`pyproject.toml`, `setup.cfg`, YAML, JSON, INI,
  `Procfile`, `Dockerfile`) count as references, so `pkg.tasks:run` in a scheduler config
  wires `run` in.
* Parsed modules are cached in `.wirecheck/cache.json` keyed by content hash (JSON, never
  pickle, so a hostile repository cannot plant executable cache data).

### 4–5. Changeset and base index (`gitdiff`)
* `git diff --unified=0 -M <base>` gives added line numbers per file; untracked files
  are wholly new. Renames are tracked so a moved file is not treated as new code.
* The base version of each changed file is read with `git show <base>:<path>` and parsed
  in memory. A symbol is **new** when its qualified name is absent from the base version
  of its file. Only new symbols and added lines can produce findings.
* Base defaults to `HEAD` (uncommitted work). In CI, `--base origin/main` resolves to the
  merge base so only the PR's own changes are judged.

### 6. Convention miner (`conventions.mine`)
Mined from all non-test, non-changed modules, each as `(value, support, confidence)`:

| Convention | Signal |
| --- | --- |
| Naming per kind | snake_case / camelCase / PascalCase / UPPER_CASE share for functions, methods, classes, constants |
| Import style | share of intra-package imports that are relative vs absolute |
| Logging | share of library modules using `logging` vs calling `print` |
| Error handling | rate of bare `except:` |
| Docstrings, type hints | share of public functions with them |
| Test layout | how often a source module `x.py` has `test_x.py` (or `x_test.py`) |
| **Registration hubs** | per package directory: a module that imports at least 80% of its sibling modules (and at least 3) is a *hub*, e.g. a `routers/__init__.py` or `handlers/registry.py` |

A convention is only enforced when `support >= min_support` (default 8) and
`confidence >= min_confidence` (default 0.8). `wirecheck conventions` prints them, so the
rules the gate enforces are visible and explainable.

### 7. Checks (`checks/`)

**Grounding: does what the new code uses actually exist?**

| Rule | Severity | Fires when |
| --- | --- | --- |
| WC101 unresolved-import | error | `from project.mod import X` where `X` is not defined, re-exported or a submodule; or `import project.missing` |
| WC102 unknown-package | error / warning | a third-party import that is not stdlib, not declared in any dependency file, not installed (error); installed but undeclared (warning) |
| WC103 unresolved-attribute | error | `mod.X` where `mod` is an imported project module that has no `X` |
| WC104 undefined-name | error | a name read in new code that is bound nowhere in the module and is not a builtin |

**Wiring: is the new code connected to the rest of the project?**

| Rule | Severity | Fires when |
| --- | --- | --- |
| WC201 orphan-symbol | warning | a new top-level function or class that nothing references: no import, no call, no attribute, no string, no `__all__`, no config file; decorated, dunder, entry-point and test code are exempt |
| WC202 unwired-module | error | a new module that nothing imports, that is not a test, script, entry point or framework-loaded file, and whose package does no dynamic discovery |
| WC203 missed-registration | error | a new module sits next to siblings that a hub module registers, and the hub does not register it |
| WC204 orphan-method | info | a new method whose name is read nowhere in the project |

**Duplication: did the agent rebuild something the project already has?**

| Rule | Severity | Fires when |
| --- | --- | --- |
| WC301 duplicate-helper | warning | a new function's structural fingerprint equals an existing function's (body of 3+ statements) |
| WC302 reinvented-helper | info | a new function has the same name and arity as an existing project function in another module |

**Conventions: does the new code look like this project's code?**

| Rule | Severity | Fires when |
| --- | --- | --- |
| WC401 naming-drift | warning | a new name breaks the mined naming style for its kind |
| WC402 print-in-logging-codebase | warning | new `print()` in library code of a project that logs |
| WC403 import-style-drift | info | relative import where the project uses absolute, or the reverse |
| WC404 bare-except-drift | warning | new bare `except:` in a project that avoids them |
| WC405 missing-test | warning | a new source module with no matching test file where the project pairs them |
| WC406 / WC407 docstring / type-hint drift | info | new public function without them where the project consistently has them |

### 8. Reporting and gating
* Formats: `text` (grouped, with a fix hint per finding), `json`, `sarif` (GitHub code
  scanning), `github` (workflow annotations), `markdown` (PR comment).
* Exit code is 1 when any finding is at or above `fail_on` (default `error`).
* Severity can be overridden per rule; rules can be disabled; findings can be suppressed
  inline.

## Front ends

| Front end | How it uses the engine |
| --- | --- |
| `wirecheck check` | the gate on the working tree, staged files, a base revision, or explicit files |
| `wirecheck context "task"` | conventions summary + task-ranked repository map under a token budget |
| `wirecheck map`, `wirecheck conventions` | the two halves of `context` on their own |
| Claude Code `Stop` hook (`wirecheck hook claude-stop`) | blocks the end of a turn with the findings as the reason, so the agent fixes them; honours `stop_hook_active` to never loop forever |
| git pre-commit (`wirecheck install git`) | checks staged changes |
| GitHub Action (`action.yml`) | checks the PR against its base, uploads SARIF, annotates lines |
| MCP server (`wirecheck mcp`) | stdio JSON-RPC exposing `check`, `context`, `conventions`, `find_symbol` to any MCP client (Codex, Gemini CLI, Cursor, Claude Code) |

## Context builder (`repomap`)
A graph of modules is built from imports and cross-module references. Personalised
PageRank is seeded by (a) files in the current change and (b) modules whose names,
symbols or docstrings match words from the task. The top modules are rendered as
signature-only outlines until the token budget (default 2,000 tokens, about 4 characters
per token) is used. This follows the repository-map idea popularised by Aider and the
structure-aware indexing result of HYDRA (arXiv 2602.11671), and keeps the prompt short
because model accuracy falls as input grows (Chroma, "Context Rot", 2025).

## Limits of v1
* Python only. The parser sits behind a small interface so a tree-sitter backend for
  TypeScript can be added without touching the checks.
* Static analysis cannot see wiring done at runtime by name strings built dynamically.
  Those cases are exempt rather than guessed, and can be marked with `entry_points` in
  config.
* It does not run tests or judge whether the logic is right; it judges whether the code
  is grounded, wired and in keeping with the project.
