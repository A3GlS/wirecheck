"""The gate: every rule that judges a change against the project.

Rules are grouped by the failure they catch:

* WC1xx grounding: the new code uses something that does not exist.
* WC2xx wiring: the new code exists but nothing connects it to the project.
* WC3xx duplication: the new code rebuilds something the project already has.
* WC4xx conventions: the new code does not look like the rest of the project.

Each rule only looks at added lines or new symbols, and stays silent whenever the
answer cannot be known statically.
"""

from __future__ import annotations

import builtins
import difflib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .config import Config
from .conventions import OTHER, Conventions, Hub, find_hubs, naming_style
from .deps import DependencyOracle
from .gitdiff import ChangeSet
from .index import ProjectIndex
from .model import Finding, Module, Severity, Symbol
from .pyparse import parse_module

_BUILTIN_NAMES = set(dir(builtins)) | {
    "__file__",
    "__name__",
    "__doc__",
    "__builtins__",
    "__spec__",
    "__loader__",
    "__package__",
    "__path__",
    "__annotations__",
    "__dict__",
    "__class__",
    "__qualname__",
    "__module__",
    "__debug__",
    "__all__",
    "reveal_type",
    "reveal_locals",
}

# Decorators that wrap or describe a function without registering it anywhere.
_NON_REGISTERING_DECORATORS = {
    "dataclass",
    "dataclasses.dataclass",
    "functools.wraps",
    "wraps",
    "functools.cache",
    "cache",
    "functools.lru_cache",
    "lru_cache",
    "functools.cached_property",
    "cached_property",
    "property",
    "staticmethod",
    "classmethod",
    "typing.overload",
    "overload",
    "typing.final",
    "final",
    "abstractmethod",
    "abc.abstractmethod",
    "contextmanager",
    "contextlib.contextmanager",
    "asynccontextmanager",
    "contextlib.asynccontextmanager",
    "total_ordering",
    "functools.total_ordering",
    "deprecated",
    "typing_extensions.deprecated",
    "warnings.deprecated",
    "unique",
    "enum.unique",
}


@dataclass
class CheckContext:
    index: ProjectIndex
    changes: ChangeSet
    conventions: Conventions
    deps: DependencyOracle
    base_modules: dict[str, Module | None] = field(default_factory=dict)
    new_symbol_cache: dict[str, list[Symbol]] = field(default_factory=dict)

    @property
    def config(self) -> Config:
        return self.index.config

    def changed_modules(self) -> Iterator[Module]:
        for path in self.changes.changed_files:
            m = self.index.by_path.get(path)
            if m is not None and not m.parse_error:
                yield m

    def new_symbols(self, m: Module) -> list[Symbol]:
        if m.path not in self.new_symbol_cache:
            base = self.base_modules.get(m.path)
            self.new_symbol_cache[m.path] = [
                s for s in m.symbols.values() if base is None or s.qualname not in base.symbols
            ]
        return self.new_symbol_cache[m.path]

    def is_library(self, m: Module) -> bool:
        return not (m.is_test or m.is_entry or self.config.is_entry(m.path))

    def trusted(self, key: str):
        cfg = self.config
        return self.conventions.trusted(key, cfg.min_support, cfg.min_confidence)


def _finding(rule: str, sev: Severity, m: Module, line: int, msg: str, hint: str = "", symbol: str = "") -> Finding:
    return Finding(rule=rule, severity=sev, path=m.path, line=line, message=msg, hint=hint, symbol=symbol)


def _close(name: str, options: set[str] | list[str]) -> str:
    matches = difflib.get_close_matches(name, sorted(options), n=3, cutoff=0.7)
    return f"Did you mean {', '.join(f'`{x}`' for x in matches)}?" if matches else ""


def _public_names(m: Module) -> set[str]:
    return {n for n in (set(m.symbols) | m.top_bound) if "." not in n}


# =========================================================================== WC1xx
def check_unresolved_imports(ctx: CheckContext) -> Iterator[Finding]:
    idx = ctx.index
    for m in ctx.changed_modules():
        for imp in m.imports:
            if not ctx.changes.is_new_line(m.path, imp.line) or imp.in_try:
                continue
            if not idx.is_project_module(imp.module):
                continue
            target = idx.resolve(imp.module)
            if imp.name is None or imp.is_star:
                if target is not None:
                    continue
                parent_name, _, last = imp.module.rpartition(".")
                parent = idx.resolve(parent_name) if parent_name else None
                if parent is not None and idx.module_defines(parent, last) is not False:
                    continue
                siblings = {n.rsplit(".", 1)[-1] for n in idx.modules if n.rpartition(".")[0] == parent_name}
                yield _finding(
                    "WC101",
                    Severity.ERROR,
                    m,
                    imp.line,
                    f"`{imp.module}` is not a module in this project",
                    _close(last, siblings) or f"Modules in `{parent_name or 'the project'}` are listed by `wirecheck map`.",
                    imp.module,
                )
                continue
            if target is None:
                submodule = f"{imp.module}.{imp.name}"
                is_namespace = any(n.startswith(imp.module + ".") for n in idx.modules)
                if is_namespace and submodule in idx.modules:
                    continue
                if is_namespace:
                    options = {n.rsplit(".", 1)[-1] for n in idx.modules if n.rpartition(".")[0] == imp.module}
                    yield _finding(
                        "WC101",
                        Severity.ERROR,
                        m,
                        imp.line,
                        f"`{imp.name}` does not exist in `{imp.module}`",
                        _close(imp.name, options),
                        submodule,
                    )
                else:
                    yield _finding(
                        "WC101",
                        Severity.ERROR,
                        m,
                        imp.line,
                        f"`{imp.module}` is not a module in this project",
                        _close(imp.module, set(idx.modules)),
                        imp.module,
                    )
                continue
            if idx.module_defines(target, imp.name) is False:
                yield _finding(
                    "WC101",
                    Severity.ERROR,
                    m,
                    imp.line,
                    f"`{imp.name}` is not defined in `{imp.module}`",
                    _close(imp.name, _public_names(target)) or f"Check `{target.path}` for the real name.",
                    f"{imp.module}.{imp.name}",
                )


def check_unknown_packages(ctx: CheckContext) -> Iterator[Finding]:
    deps = ctx.deps
    declared_any = bool(deps.declared)
    for m in ctx.changed_modules():
        seen: set[str] = set()
        for imp in m.imports:
            if imp.level or not imp.module or not ctx.changes.is_new_line(m.path, imp.line):
                continue
            top = imp.module.split(".")[0]
            if top in seen:
                continue
            seen.add(top)
            kind = deps.classify(top)
            if kind == "unknown" and not imp.in_try:
                yield _finding(
                    "WC102",
                    Severity.ERROR,
                    m,
                    imp.line,
                    f"package `{top}` is not installed and not declared as a dependency",
                    "It may not exist (a hallucinated package). Check the name on PyPI before adding it.",
                    top,
                )
            elif kind == "installed-undeclared" and declared_any and not imp.in_try:
                sev = Severity.INFO if m.is_test else Severity.WARNING
                yield _finding(
                    "WC102",
                    sev,
                    m,
                    imp.line,
                    f"package `{top}` is installed here but not declared in the project's dependencies",
                    "Add it to pyproject.toml / requirements so other environments get it.",
                    top,
                )


def _module_aliases(ctx: CheckContext, m: Module) -> dict[str, Module]:
    """Local names in `m` that refer to project modules."""
    idx = ctx.index
    out: dict[str, Module] = {}
    for imp in m.imports:
        if imp.is_star:
            continue
        if imp.name is None:
            if "." in imp.alias:  # `import a.b` binds `a`
                target = idx.resolve(imp.module.split(".")[0])
                if target:
                    out[imp.module.split(".")[0]] = target
            else:
                target = idx.resolve(imp.module)
                if target:
                    out[imp.alias] = target
        else:
            target = idx.resolve(f"{imp.module}.{imp.name}")
            if target:
                out[imp.alias] = target
    return out


def check_unresolved_attributes(ctx: CheckContext) -> Iterator[Finding]:
    idx = ctx.index
    for m in ctx.changed_modules():
        aliases = _module_aliases(ctx, m)
        if not aliases:
            continue
        reported: set[tuple[str, str]] = set()
        for ref in m.attr_refs:
            target = aliases.get(ref.base)
            if target is None or not ctx.changes.is_new_line(m.path, ref.line):
                continue
            if (ref.base, ref.attr) in reported:
                continue
            if idx.module_defines(target, ref.attr) is False:
                reported.add((ref.base, ref.attr))
                yield _finding(
                    "WC103",
                    Severity.ERROR,
                    m,
                    ref.line,
                    f"`{ref.base}.{ref.attr}`: module `{target.name}` has no `{ref.attr}`",
                    _close(ref.attr, _public_names(target)) or f"Check `{target.path}` for the real name.",
                    f"{target.name}.{ref.attr}",
                )


def check_undefined_names(ctx: CheckContext) -> Iterator[Finding]:
    for m in ctx.changed_modules():
        if m.has_star_import or {"globals", "locals", "exec", "vars"} & m.referenced_names:
            continue
        known = m.bound_names | _BUILTIN_NAMES
        reported: set[str] = set()
        for use in m.name_loads:
            if use.name in known or use.name in reported:
                continue
            if not ctx.changes.is_new_line(m.path, use.line):
                continue
            reported.add(use.name)
            options = {s.name for s in ctx.index.all_symbols()}
            yield _finding(
                "WC104",
                Severity.ERROR,
                m,
                use.line,
                f"`{use.name}` is used but never defined or imported in this module",
                _close(use.name, options | m.bound_names) or "Import it, define it, or fix the name.",
                use.name,
            )


# =========================================================================== WC2xx
def _registers(decorators: list[str]) -> bool:
    return any(d and d not in _NON_REGISTERING_DECORATORS for d in decorators)


def _external_bases(ctx: CheckContext, sym: Symbol) -> bool:
    """True when a class extends something outside the project (a framework base)."""
    project_classes = {s.name for s in ctx.index.all_symbols() if s.kind == "class"}
    for base in sym.bases:
        short = base.rsplit(".", 1)[-1]
        if not base or short in ("object", "Exception", "BaseException", "ValueError", "RuntimeError", "TypeError",
                                 "KeyError", "LookupError", "OSError", "Enum", "IntEnum", "StrEnum", "NamedTuple",
                                 "TypedDict", "Protocol", "Generic", "ABC"):
            continue
        if short not in project_classes:
            return True
    return False


def _reference_kind(ctx: CheckContext, m: Module, sym: Symbol) -> str:
    """'none', 'tests' (only tests use it) or 'code'."""
    idx = ctx.index
    if m.dunder_all and sym.name in m.dunder_all:
        return "code"
    if idx.config_mentions(m.name, sym.name):
        return "code"
    users = idx.referencing_modules(sym.name)
    if not users:
        return "none"
    if all(idx.modules[u].is_test for u in users if u in idx.modules):
        return "tests"
    return "code"


def check_orphans(ctx: CheckContext, skip_modules: set[str]) -> Iterator[Finding]:
    cfg = ctx.config
    for m in ctx.changed_modules():
        if not ctx.is_library(m) or m.name in skip_modules:
            continue
        for sym in ctx.new_symbols(m):
            if sym.kind not in ("function", "class") or sym.is_dunder or sym.name in ("main", "cli", "app"):
                continue
            if cfg.decorated_is_wired and _registers(sym.decorators):
                continue
            if sym.kind == "class" and _external_bases(ctx, sym):
                continue
            kind = _reference_kind(ctx, m, sym)
            if kind == "none":
                yield _finding(
                    "WC201",
                    Severity.WARNING,
                    m,
                    sym.line,
                    f"new {sym.kind} `{sym.name}` is never used anywhere in the project",
                    "Call it from the code path that needs it, export it, or remove it.",
                    sym.qualname,
                )
            elif kind == "tests":
                yield _finding(
                    "WC201",
                    Severity.INFO,
                    m,
                    sym.line,
                    f"new {sym.kind} `{sym.name}` is only used by tests; no application code calls it",
                    "Wire it into the feature it was written for.",
                    sym.qualname,
                )


def _dynamic_discovery_near(ctx: CheckContext, m: Module) -> bool:
    pkg_dir = str(PurePosixPath(m.path).parent)
    parent_dir = str(PurePosixPath(pkg_dir).parent)
    for other in ctx.index.by_path.values():
        if other.dynamic_imports and str(PurePosixPath(other.path).parent) in (pkg_dir, parent_dir):
            return True
    return False


def check_unwired_modules(ctx: CheckContext, hubs: dict[str, Hub]) -> tuple[list[Finding], set[str]]:
    """Return findings and the set of module names already reported (to avoid duplicate noise)."""
    idx = ctx.index
    findings: list[Finding] = []
    reported: set[str] = set()
    for m in ctx.changed_modules():
        if m.path not in ctx.changes.new_files or m.path in ctx.changes.renamed_from:
            continue
        if not ctx.is_library(m) or m.is_package:
            continue
        hub = hubs.get(str(PurePosixPath(m.path).parent))
        if hub is not None and m.name not in _imports_of(idx.modules.get(hub.hub_module)):
            findings.append(
                _finding(
                    "WC203",
                    Severity.ERROR,
                    m,
                    1,
                    f"new module `{m.name}` is not registered in `{hub.hub_path}`, "
                    f"where {len(hub.registered)} of its {len(hub.siblings)} sibling modules are",
                    f"Register it in `{hub.hub_path}` the same way its siblings are.",
                    m.name,
                )
            )
            reported.add(m.name)
            continue
        importers = idx.importers_of(m.name)
        if idx.config_mentions(m.name) or _dynamic_discovery_near(ctx, m):
            continue
        code_importers = {i for i in importers if i in idx.modules and not idx.modules[i].is_test}
        if code_importers:
            continue
        top_level = "." not in m.name
        if importers:
            findings.append(
                _finding(
                    "WC202",
                    Severity.WARNING,
                    m,
                    1,
                    f"new module `{m.name}` is only imported by tests; no application code uses it",
                    "Import it where the feature needs it.",
                    m.name,
                )
            )
        else:
            findings.append(
                _finding(
                    "WC202",
                    Severity.WARNING if top_level else Severity.ERROR,
                    m,
                    1,
                    f"new module `{m.name}` is not imported anywhere in the project",
                    "Import it from the code that should use it, or register it as an entry point in config.",
                    m.name,
                )
            )
        reported.add(m.name)
    return findings, reported


def _imports_of(m: Module | None) -> set[str]:
    if m is None:
        return set()
    out: set[str] = set()
    for imp in m.imports:
        out.add(imp.module)
        if imp.name and imp.name != "*":
            out.add(f"{imp.module}.{imp.name}")
    return out


def check_orphan_methods(ctx: CheckContext) -> Iterator[Finding]:
    idx = ctx.index
    method_names: dict[str, int] = {}
    for s in idx.all_symbols():
        if s.kind == "method":
            method_names[s.name] = method_names.get(s.name, 0) + 1
    for m in ctx.changed_modules():
        if not ctx.is_library(m):
            continue
        for sym in ctx.new_symbols(m):
            if sym.kind != "method" or sym.is_dunder or sym.decorators:
                continue
            if method_names.get(sym.name, 0) > 1:
                continue  # an override or a protocol method
            owner = m.symbols.get(sym.qualname.split(".")[0])
            if owner is not None and _external_bases(ctx, owner):
                continue  # likely a framework hook such as `get` or `handle`
            if idx.referencing_modules(sym.name):
                continue
            yield _finding(
                "WC204",
                Severity.INFO,
                m,
                sym.line,
                f"new method `{sym.qualname}` is never called anywhere in the project",
                "Call it, or remove it if it was speculative.",
                sym.qualname,
            )


# =========================================================================== WC3xx
def check_duplicates(ctx: CheckContext) -> Iterator[Finding]:
    idx = ctx.index
    new_keys = {(s.path, s.qualname) for m in ctx.changed_modules() for s in ctx.new_symbols(m)}
    by_hash: dict[str, list[Symbol]] = {}
    by_name: dict[str, list[Symbol]] = {}
    for s in idx.all_symbols():
        if (s.path, s.qualname) in new_keys or s.kind not in ("function", "method"):
            continue
        mod = idx.by_path.get(s.path)
        if mod is None or mod.is_test:
            continue
        if s.body_hash and s.body_size >= 3:
            by_hash.setdefault(s.body_hash, []).append(s)
        if s.kind == "function":
            by_name.setdefault(s.name, []).append(s)
    for m in ctx.changed_modules():
        if m.is_test:
            continue
        imported = {imp.name for imp in m.imports if imp.name}
        for sym in ctx.new_symbols(m):
            if sym.kind not in ("function", "method"):
                continue
            twins = by_hash.get(sym.body_hash, []) if sym.body_size >= 3 else []
            if twins:
                t = twins[0]
                yield _finding(
                    "WC301",
                    Severity.WARNING,
                    m,
                    sym.line,
                    f"`{sym.qualname}` duplicates the logic of existing `{t.qualname}` ({t.path}:{t.line})",
                    f"Reuse `{t.module}.{t.qualname}` instead of a copy.",
                    sym.qualname,
                )
                continue
            if sym.kind != "function" or sym.name in imported:
                continue
            if "_" not in sym.name.strip("_") and len(sym.name) < 10:
                continue
            same = [s for s in by_name.get(sym.name, []) if s.module != m.name and s.arg_count == sym.arg_count]
            if same:
                t = same[0]
                yield _finding(
                    "WC302",
                    Severity.INFO,
                    m,
                    sym.line,
                    f"`{sym.name}` already exists in `{t.module}` ({t.path}:{t.line}) with the same arguments",
                    f"Import `{t.module}.{t.name}` if it does the same job.",
                    sym.qualname,
                )


# =========================================================================== WC4xx
def check_naming(ctx: CheckContext) -> Iterator[Finding]:
    for m in ctx.changed_modules():
        if m.is_test:
            continue
        for sym in ctx.new_symbols(m):
            if sym.kind not in ("function", "method", "class") or sym.is_dunder:
                continue
            conv = ctx.trusted(f"naming.{sym.kind}")
            if not conv:
                continue
            style = naming_style(sym.name)
            if style != OTHER and style != conv.value:
                yield _finding(
                    "WC401",
                    Severity.WARNING,
                    m,
                    sym.line,
                    f"{sym.kind} `{sym.name}` is {style}, but this project names {sym.kind}s in {conv.value} "
                    f"({conv.confidence:.0%} of {conv.support})",
                    "Rename it to match the project's style.",
                    sym.qualname,
                )


def check_print(ctx: CheckContext) -> Iterator[Finding]:
    conv = ctx.trusted("output.library")
    if not conv or conv.value != "logging":
        return
    for m in ctx.changed_modules():
        if not ctx.is_library(m):
            continue
        for line in m.print_calls:
            if ctx.changes.is_new_line(m.path, line):
                yield _finding(
                    "WC402",
                    Severity.WARNING,
                    m,
                    line,
                    f"`print()` in library code; this project logs ({conv.confidence:.0%} of {conv.support} modules)",
                    "Use the module's logger (logging.getLogger(__name__)).",
                )


def check_import_style(ctx: CheckContext) -> Iterator[Finding]:
    conv = ctx.trusted("imports.intra_project")
    if not conv:
        return
    for m in ctx.changed_modules():
        if m.is_test or "." not in m.name:
            continue
        for imp in m.imports:
            if not ctx.changes.is_new_line(m.path, imp.line):
                continue
            if imp.level > 0 and conv.value == "absolute":
                yield _finding("WC403", Severity.INFO, m, imp.line,
                               "relative import, but this project uses absolute imports "
                               f"({conv.confidence:.0%} of {conv.support})",
                               f"Write `from {imp.module} import ...`.")
            elif imp.level == 0 and conv.value == "relative" and ctx.index.is_project_module(imp.module):
                yield _finding("WC403", Severity.INFO, m, imp.line,
                               "absolute import of project code, but this project uses relative imports "
                               f"({conv.confidence:.0%} of {conv.support})",
                               "Use a relative import like its neighbours.")


def check_bare_except(ctx: CheckContext) -> Iterator[Finding]:
    conv = ctx.trusted("errors.bare_except")
    if not conv or conv.value != "no_bare_except":
        return
    for m in ctx.changed_modules():
        for line in m.bare_excepts:
            if ctx.changes.is_new_line(m.path, line):
                yield _finding("WC404", Severity.WARNING, m, line,
                               "bare `except:` swallows every error; this project does not use them "
                               f"({conv.confidence:.0%} of {conv.support} modules)",
                               "Catch the specific exception you expect.")


def check_missing_tests(ctx: CheckContext) -> Iterator[Finding]:
    conv = ctx.trusted("tests.per_module")
    if not conv or conv.value != "paired":
        return
    test_names = {PurePosixPath(m.path).name for m in ctx.index.by_path.values() if m.is_test}
    for m in ctx.changed_modules():
        if m.path not in ctx.changes.new_files or not ctx.is_library(m) or m.is_package:
            continue
        stem = PurePosixPath(m.path).stem
        if stem.startswith("_") or not any(not s.is_private for s in m.top_level()):
            continue
        if {f"test_{stem}.py", f"{stem}_test.py"} & test_names:
            continue
        yield _finding("WC405", Severity.WARNING, m, 1,
                       f"new module `{m.name}` has no `test_{stem}.py`; this project pairs modules with tests "
                       f"({conv.confidence:.0%} of {conv.support})",
                       f"Add `test_{stem}.py` next to the other tests.", m.name)


def check_docs_and_types(ctx: CheckContext) -> Iterator[Finding]:
    docs = ctx.trusted("docs.public_functions")
    types = ctx.trusted("types.public_functions")
    for m in ctx.changed_modules():
        if not ctx.is_library(m):
            continue
        for sym in ctx.new_symbols(m):
            if sym.kind not in ("function", "method") or sym.is_private or sym.is_dunder:
                continue
            if docs and docs.value == "documented" and not sym.has_docstring:
                yield _finding("WC406", Severity.INFO, m, sym.line,
                               f"public `{sym.qualname}` has no docstring; {docs.confidence:.0%} of this project's "
                               "public functions have one", "Add a one-line docstring.", sym.qualname)
            if types and types.value == "annotated" and not sym.annotated:
                yield _finding("WC407", Severity.INFO, m, sym.line,
                               f"public `{sym.qualname}` is not fully type-annotated; {types.confidence:.0%} of this "
                               "project's public functions are", "Annotate its parameters and return type.",
                               sym.qualname)


# =========================================================================== driver
def build_base_modules(index: ProjectIndex, changes: ChangeSet) -> dict[str, Module | None]:
    out: dict[str, Module | None] = {}
    for path in changes.changed_files:
        src = changes.base_sources.get(path)
        mod = index.by_path.get(path)
        if src is None or mod is None:
            out[path] = None
            continue
        out[path] = parse_module(src, path, mod.name, is_test=mod.is_test)
    return out


def run_checks(ctx: CheckContext) -> list[Finding]:
    cfg = ctx.config
    findings: list[Finding] = []

    def add(rule_iter: Iterator[Finding] | list[Finding]) -> None:
        findings.extend(rule_iter)

    add(check_unresolved_imports(ctx))
    add(check_unknown_packages(ctx))
    add(check_unresolved_attributes(ctx))
    add(check_undefined_names(ctx))
    hubs = find_hubs(ctx.index, set(ctx.changes.new_files))
    module_findings, reported_modules = check_unwired_modules(ctx, hubs)
    add(module_findings)
    add(check_orphans(ctx, reported_modules))
    add(check_orphan_methods(ctx))
    add(check_duplicates(ctx))
    add(check_naming(ctx))
    add(check_print(ctx))
    add(check_import_style(ctx))
    add(check_bare_except(ctx))
    add(check_missing_tests(ctx))
    add(check_docs_and_types(ctx))

    out: list[Finding] = []
    for f in findings:
        if not cfg.rule_enabled(f.rule):
            continue
        mod = ctx.index.by_path.get(f.path)
        if mod is not None:
            sup = mod.suppressions.get(f.line, set())
            if "*" in sup or f.rule in sup:
                continue
        if f.rule in cfg.severity:
            f.severity = cfg.severity[f.rule]
        out.append(f)
    out.sort(key=lambda f: (f.path, f.line, f.rule))
    return out


CHECKS: dict[str, Callable[..., object]] = {
    "WC101": check_unresolved_imports,
    "WC102": check_unknown_packages,
    "WC103": check_unresolved_attributes,
    "WC104": check_undefined_names,
}
