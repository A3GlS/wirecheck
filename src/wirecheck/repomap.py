"""Context builder: a short, task-specific "contract card" for an agent, before it writes.

The card has two parts:

* the contracts that apply (registration hubs, co-change partners, mined conventions), and
* a repository map: modules ranked by personalised PageRank over the module graph,
  seeded by the words of the task and by the files being changed, rendered as one-line
  signatures under a token budget (about four characters per token).

Everything here is deterministic: the same repository and task give the same card.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from .index import ProjectIndex
from .model import Module, Symbol

CHARS_PER_TOKEN = 4
DAMPING = 0.85

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "then", "than", "but", "not",
    "add", "new", "make", "use", "using", "should", "would", "could", "can", "all", "any", "are", "was",
    "were", "has", "have", "had", "its", "our", "your", "you", "they", "them", "there", "where", "which",
    "who", "what", "how", "why", "also", "only", "each", "every", "some", "more", "most", "via", "per",
    "fix", "bug", "issue", "implement", "support", "change", "update", "please", "need", "needs", "want",
    "way", "let", "get", "set", "out", "off", "own", "too", "very", "just", "like", "so", "if", "else",
    "def", "class", "self", "none", "true", "false", "return", "import", "py", "file", "files", "code",
    "function", "method", "module", "test", "tests",
}  # fmt: skip
_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


# ------------------------------------------------------------------ words
def split_identifier(name: str) -> list[str]:
    """`HTTPClient.send_request` -> ["http", "client", "send", "request"]."""
    out: list[str] = []
    for chunk in re.split(r"[._\-/\s]+", name):
        out.extend(p.lower() for p in _CAMEL_RE.findall(chunk))
    return out


def _stem(word: str) -> str:
    """A tiny plural folder: invoices -> invoice, classes -> class, entries -> entry."""
    if len(word) <= 3:
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "xes", "zes", "ches", "shes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def task_words(task: str) -> tuple[set[str], set[str]]:
    """(stemmed words, raw identifiers) mentioned in the task."""
    idents = {w for w in _WORD_RE.findall(task or "") if len(w) >= 3}
    words: set[str] = set()
    for ident in idents:
        for part in split_identifier(ident):
            if len(part) >= 3 and part not in _STOPWORDS:
                words.add(_stem(part))
    return words, {i for i in idents if i.lower() not in _STOPWORDS}


# ------------------------------------------------------------------ graph
def _target_module(index: ProjectIndex, module: str, name: str | None) -> str | None:
    if name and name != "*" and f"{module}.{name}" in index.modules:
        return f"{module}.{name}"
    parts = module.split(".")
    while parts:
        cand = ".".join(parts)
        if cand in index.modules:
            return cand
        parts.pop()
    return None


def _graph_nodes(index: ProjectIndex, include_tests: bool = False) -> list[str]:
    nodes = sorted(n for n, m in index.modules.items() if not m.parse_error and (include_tests or not m.is_test))
    if not nodes:
        nodes = sorted(index.modules)
    return nodes


def module_graph(index: ProjectIndex, include_tests: bool = False) -> dict[str, dict[str, float]]:
    """Weighted directed graph: user module -> module it depends on.

    Edges come from imports between project modules (weight 1 per imported binding) and
    from cross-module references to top-level names defined in exactly one or two
    modules (weight 0.5), which catches uses through re-exports and attribute access.
    """
    nodes = _graph_nodes(index, include_tests)
    node_set = set(nodes)
    graph: dict[str, dict[str, float]] = {n: {} for n in nodes}

    definers: dict[str, list[str]] = {}
    for n in nodes:
        for s in index.modules[n].top_level():
            if s.is_dunder or len(s.name) < 4:
                continue
            definers.setdefault(s.name, []).append(n)

    for n in nodes:
        m = index.modules[n]
        out = graph[n]
        for imp in m.imports:
            if not index.is_project_module(imp.module):
                continue
            t = _target_module(index, imp.module, imp.name)
            if t and t != n and t in node_set:
                out[t] = out.get(t, 0.0) + 1.0
        for ident in sorted(m.referenced_names):
            defs = definers.get(ident)
            if not defs or len(defs) > 2:
                continue
            for t in defs:
                if t != n:
                    out[t] = out.get(t, 0.0) + 0.5
    return graph


def pagerank(
    graph: dict[str, dict[str, float]],
    personalization: dict[str, float] | None = None,
    damping: float = DAMPING,
    max_iter: int = 100,
    tol: float = 1e-10,
    reverse_weight: float = 0.3,
) -> dict[str, float]:
    """Personalised PageRank by power iteration (pure Python, deterministic).

    Rank flows along dependency edges (from a user to what it uses) and, with
    `reverse_weight`, back to the users, so a seed lifts both what it calls and
    what calls it.
    """
    nodes = sorted(graph)
    if not nodes:
        return {}
    edges: dict[str, dict[str, float]] = {n: dict(graph[n]) for n in nodes}
    if reverse_weight:
        for src in nodes:
            for dst, w in graph[src].items():
                if dst in edges:
                    edges[dst][src] = edges[dst].get(src, 0.0) + w * reverse_weight
    out_weight = {n: sum(edges[n].values()) for n in nodes}

    pers = {n: max(0.0, float((personalization or {}).get(n, 0.0))) for n in nodes}
    total = sum(pers.values())
    if total <= 0:
        pers = {n: 1.0 / len(nodes) for n in nodes}
    else:
        pers = {n: v / total for n, v in pers.items()}

    rank = dict(pers)
    for _ in range(max_iter):
        dangling = sum(rank[n] for n in nodes if out_weight[n] == 0)
        new = {n: (1.0 - damping) * pers[n] + damping * dangling * pers[n] for n in nodes}
        for src in nodes:
            ow = out_weight[src]
            if ow == 0:
                continue
            share = damping * rank[src] / ow
            for dst in sorted(edges[src]):
                new[dst] += share * edges[src][dst]
        delta = sum(abs(new[n] - rank[n]) for n in nodes)
        rank = new
        if delta < tol:
            break
    return rank


# ------------------------------------------------------------------ seeds
def _module_words(m: Module) -> set[str]:
    words = {_stem(w) for w in split_identifier(PurePosixPath(m.path).with_suffix("").as_posix())}
    return {w for w in words if w not in {"src", "lib", "init", "py"}}


def seed_scores(index: ProjectIndex, task: str = "", changed: Iterable[str] | None = None) -> dict[str, float]:
    words, idents = task_words(task)
    scores: dict[str, float] = {}
    for name in sorted(index.modules):
        m = index.modules[name]
        if m.parse_error:
            continue
        score = 0.0
        if words:
            score += 3.0 * len(words & _module_words(m))
            sym_hits = 0
            for s in m.symbols.values():
                if s.name in idents or s.qualname in idents:
                    score += 5.0
                    continue
                if any(_stem(p) in words for p in split_identifier(s.name)):
                    sym_hits += 1
            score += min(sym_hits, 6) * 0.5
        if score > 0:
            scores[name] = score
    for path in changed or []:
        rel = str(path).replace("\\", "/").removeprefix("./")
        m = index.by_path.get(rel)
        if m is not None:
            scores[m.name] = scores.get(m.name, 0.0) + 10.0
    return scores


def rank_modules(
    index: ProjectIndex, task: str = "", changed: Iterable[str] | None = None, include_tests: bool = False
) -> list[tuple[str, float]]:
    graph = module_graph(index, include_tests)
    seeds = {k: v for k, v in seed_scores(index, task, changed).items() if k in graph}
    rank = pagerank(graph, seeds or None)
    # Seeds first among near-ties: add a small deterministic bonus proportional to the seed score.
    top_seed = max(seeds.values(), default=0.0)
    final = {n: r + (0.25 * seeds.get(n, 0.0) / top_seed if top_seed else 0.0) for n, r in rank.items()}
    return sorted(final.items(), key=lambda kv: (-kv[1], kv[0]))


# ------------------------------------------------------------------ outline
def _class_line(s: Symbol) -> str:
    bases = f"({', '.join(s.bases)})" if s.bases else ""
    return f"class {s.name}{bases}:"


def outline_module(m: Module, include_private: bool = False) -> list[str]:
    """`path:` then one line per class, function, method and constant."""
    lines = [f"{m.path}:"]
    syms = sorted(m.symbols.values(), key=lambda s: (s.line, s.qualname))
    for s in syms:
        depth = s.qualname.count(".")
        if depth > 1:
            continue
        if not include_private and s.is_private:
            continue
        if s.is_dunder and s.name != "__init__":
            continue
        if depth == 1:
            parent = s.qualname.split(".")[0]
            if parent not in m.symbols or m.symbols[parent].kind != "class":
                continue
            if not include_private and m.symbols[parent].is_private:
                continue
        indent = "  " * (depth + 1)
        if s.kind == "class":
            lines.append(f"{indent}{_class_line(s)}")
        elif s.kind in ("function", "method"):
            sig = s.signature or f"def {s.name}(...)"
            lines.append(f"{indent}{sig}")
        elif s.kind == "constant" and depth == 0:
            lines.append(f"{indent}{s.name} = ...")
    return lines


def render_map(
    index: ProjectIndex,
    task: str = "",
    changed: Iterable[str] | None = None,
    budget_tokens: int = 1000,
    focus: Iterable[str] | None = None,
) -> str:
    """Ranked outlines of the most relevant modules, cut at `budget_tokens`."""
    seeds_changed = list(changed or []) + list(focus or [])
    ranked = rank_modules(index, task, seeds_changed)
    budget = max(0, int(budget_tokens)) * CHARS_PER_TOKEN
    out: list[str] = []
    used = 0
    for name, _score in ranked:
        m = index.modules[name]
        block = outline_module(m)
        if len(block) <= 1 and not m.is_package:
            block.append("  (no public definitions)")
        if len(block) <= 1:
            continue
        size = sum(len(line) + 1 for line in block)
        if used + size <= budget:
            out.extend(block)
            used += size
            continue
        # Fit a truncated block if the header and at least two lines fit, then stop.
        remaining = budget - used
        partial: list[str] = []
        psize = 0
        for line in block:
            if psize + len(line) + 1 > remaining - 12:
                break
            partial.append(line)
            psize += len(line) + 1
        if len(partial) >= 3:
            partial.append("  ...")
            out.extend(partial)
        break
    return "\n".join(out) + ("\n" if out else "")


# ------------------------------------------------------------------ contracts
def load_contracts(root: Path):
    """(index, conventions, config) for `root`, through the engine when it is available."""
    from .config import load_config

    cfg = load_config(root)
    try:
        from .engine import mine_contracts  # the engine is optional at import time

        index, conv = mine_contracts(root, cfg)
        return index, conv, cfg
    except ImportError:
        pass
    from .conventions import mine
    from .index import build_index

    index = build_index(root, cfg)
    return index, mine(index), cfg


def _co_change_lines(root: Path, paths: list[str], limit: int = 8) -> list[str]:
    try:
        from . import history  # optional work stream
    except ImportError:
        return []
    try:
        hist = history.mine_history(root)
    except Exception:  # noqa: BLE001 - history is a bonus; never break the card
        return []
    lines: list[str] = []
    seen: set[tuple[str, str]] = set()
    for p in paths:
        try:
            partners = hist.partners(p)
        except Exception:  # noqa: BLE001
            continue
        for r in partners:
            key = (r.antecedent, r.consequent)
            if key in seen:
                continue
            seen.add(key)
            lines.append(
                f"- When you change `{r.antecedent}`, also update `{r.consequent}` "
                f"({r.confidence:.0%} of {r.support} commits that touched it did)."
            )
            if len(lines) >= limit:
                return lines
    return lines


def _hub_lines(conv, relevant_dirs: set[str], limit: int = 6) -> list[str]:
    hubs = list(getattr(conv, "hubs", {}).values())
    chosen = [h for h in hubs if h.package_dir in relevant_dirs] or hubs
    chosen.sort(key=lambda h: (h.package_dir not in relevant_dirs, h.package_dir))
    return [
        f"- A new module in `{h.package_dir}/` must be registered in `{h.hub_path}` "
        f"({len(h.registered)} of {len(h.siblings)} sibling modules are)."
        for h in chosen[:limit]
    ]


def _convention_lines(conv, cfg) -> list[str]:
    from .conventions import render_markdown

    text = render_markdown(conv, cfg.min_support, cfg.min_confidence)
    lines = []
    for line in text.splitlines():
        if line.startswith("## Registration points"):
            break
        if line.startswith("- "):
            lines.append(line)
    return lines


def build_context(root: Path | str, task: str, budget_tokens: int = 2000, changed: list[str] | None = None) -> str:
    """The contract card for `task`: contracts that apply, then a ranked repository map."""
    root = Path(root).resolve()
    index, conv, cfg = load_contracts(root)
    changed = [str(c).replace("\\", "/") for c in (changed or [])]
    ranked = rank_modules(index, task, changed)
    top = [index.modules[n] for n, _ in ranked[:8]]
    top_paths = changed + [m.path for m in top[:5] if m.path not in changed]
    relevant_dirs = {str(PurePosixPath(p).parent) for p in top_paths}

    head: list[str] = [f"# wirecheck contract card: {task.strip() or '(no task given)'}", ""]
    if top_paths:
        head.append("Start from these files: " + ", ".join(f"`{p}`" for p in top_paths[:6]) + ".")
        head.append("")
    contracts = _hub_lines(conv, relevant_dirs) + _co_change_lines(root, top_paths)
    if contracts:
        head.append("## Contracts that apply")
        head.extend(contracts)
        head.append("")
    conventions = _convention_lines(conv, cfg)
    if conventions:
        head.append("## Conventions of this codebase")
        head.extend(conventions)
        head.append("")
    head.append("## Repository map (ranked for this task; signatures are the real ones)")
    head_text = "\n".join(head) + "\n"
    remaining = max(50, int(budget_tokens) - len(head_text) // CHARS_PER_TOKEN)
    body = render_map(index, task, changed, budget_tokens=remaining)
    return head_text + body
