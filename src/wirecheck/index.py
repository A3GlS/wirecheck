"""Project index: every module, its definitions, and who references what.

The index is the "map of the territory" that both the grounding checks (does the
symbol the agent used exist?) and the wiring checks (is the new code reachable?)
are evaluated against.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import __version__
from .config import Config
from .model import AttrRef, ImportRef, Module, NameUse, Symbol
from .pyparse import parse_module

_CONFIG_SUFFIXES = {".toml", ".cfg", ".ini", ".yaml", ".yml", ".json", ".conf"}
_CONFIG_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:[.:][A-Za-z_][A-Za-z0-9_]*)+")
_CACHE_SCHEMA = 3


def _git(root: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    return out.stdout


def list_files(root: Path, cfg: Config) -> list[str]:
    """Repo-relative posix paths of candidate files, honouring .gitignore when possible."""
    listed = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    paths: list[str]
    if listed is not None:
        paths = [p for p in listed.split("\0") if p]
        paths = [p for p in paths if (root / p).is_file()]
    else:
        paths = []
        for dirpath, dirnames, filenames in os.walk(root):
            rel_dir = Path(dirpath).relative_to(root).as_posix()
            dirnames[:] = [
                d
                for d in dirnames
                if not d.startswith(".") and not cfg.is_excluded(f"{rel_dir}/{d}/x".lstrip("./"))
            ]
            for fn in filenames:
                rel = f"{rel_dir}/{fn}" if rel_dir != "." else fn
                paths.append(rel)
    return sorted(p for p in paths if not cfg.is_excluded(p))


def detect_source_roots(root: Path, py_files: list[str], cfg: Config) -> list[str]:
    if cfg.source_roots:
        return cfg.source_roots
    roots: list[str] = []
    for candidate in ("src", "lib", "python"):
        d = root / candidate
        if d.is_dir() and any(p.startswith(candidate + "/") and p.endswith("__init__.py") for p in py_files):
            roots.append(candidate)
    roots.append(".")
    return roots


def module_name_for(rel: str, source_roots: list[str]) -> str:
    best = "."
    for sr in source_roots:
        if sr != "." and (rel == sr or rel.startswith(sr + "/")) and len(sr) > len(best if best != "." else ""):
            best = sr
    inner = rel if best == "." else rel[len(best) + 1 :]
    parts = inner[:-3].split("/") if inner.endswith(".py") else inner.split("/")
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(p for p in parts if p)


@dataclass
class ProjectIndex:
    root: Path
    config: Config
    source_roots: list[str]
    modules: dict[str, Module] = field(default_factory=dict)  # dotted name -> Module
    by_path: dict[str, Module] = field(default_factory=dict)
    config_refs: set[str] = field(default_factory=set)  # identifiers named in non-Python config files
    text_files: list[str] = field(default_factory=list)
    top_packages: set[str] = field(default_factory=set)
    _ref_names: dict[str, set[str]] | None = None

    # ---------------------------------------------------------------- lookups
    def is_project_module(self, dotted: str) -> bool:
        return bool(dotted) and dotted.split(".")[0] in self.top_packages

    def resolve(self, dotted: str) -> Module | None:
        return self.modules.get(dotted)

    def module_defines(self, mod: Module, name: str) -> bool | None:
        """True/False if `name` is (not) available from `mod`; None when it cannot be known."""
        if name in mod.symbols or name in mod.top_bound:
            return True
        if mod.dunder_all and name in mod.dunder_all:
            return True
        if f"{mod.name}.{name}" in self.modules:
            return True  # submodule
        if mod.has_star_import or mod.has_module_getattr or mod.parse_error:
            return None
        return False

    def referencing_modules(self, name: str) -> set[str]:
        """Modules that read identifier `name` anywhere (names, attributes, strings, __all__)."""
        if self._ref_names is None:
            refs: dict[str, set[str]] = {}
            for m in self.modules.values():
                for ident in m.referenced_names | m.string_refs | set(m.dunder_all or []):
                    refs.setdefault(ident, set()).add(m.name)
            self._ref_names = refs
        return self._ref_names.get(name, set())

    def importers_of(self, target: str) -> set[str]:
        """Modules that import `target` (as a module, from it, or one of its submodules)."""
        out: set[str] = set()
        for m in self.modules.values():
            for imp in m.imports:
                if imp.module == target or imp.module.startswith(target + "."):
                    out.add(m.name)
                elif imp.name and imp.name != "*" and f"{imp.module}.{imp.name}" == target:
                    out.add(m.name)
        out.discard(target)
        return out

    def config_mentions(self, module: str, name: str | None = None) -> bool:
        if name is None:
            return any(r == module or r.startswith(module + ".") or r.startswith(module + ":") for r in self.config_refs)
        return f"{module}.{name}" in self.config_refs or f"{module}:{name}" in self.config_refs

    def all_symbols(self) -> list[Symbol]:
        return [s for m in self.modules.values() for s in m.symbols.values()]


# --------------------------------------------------------------------- caching
def _cache_path(root: Path) -> Path:
    return root / ".wirecheck" / "cache.json"


def _module_from_dict(d: dict) -> Module:
    d = dict(d)
    d["symbols"] = {k: Symbol(**v) for k, v in d["symbols"].items()}
    d["imports"] = [ImportRef(**i) for i in d["imports"]]
    d["attr_refs"] = [AttrRef(**a) for a in d["attr_refs"]]
    d["name_loads"] = [NameUse(**n) for n in d["name_loads"]]
    for key in ("bound_names", "top_bound", "referenced_names", "string_refs"):
        d[key] = set(d[key])
    d["suppressions"] = {int(k): set(v) for k, v in d["suppressions"].items()}
    return Module(**d)


def _module_to_dict(m: Module) -> dict:
    d = asdict(m)
    for key in ("bound_names", "top_bound", "referenced_names", "string_refs"):
        d[key] = sorted(d[key])
    d["suppressions"] = {str(k): sorted(v) for k, v in m.suppressions.items()}
    return d


def _load_cache(root: Path) -> dict:
    p = _cache_path(root)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if data.get("schema") != _CACHE_SCHEMA or data.get("version") != __version__:
        return {}
    return data.get("files", {})


def _save_cache(root: Path, entries: dict) -> None:
    p = _cache_path(root)
    try:
        p.parent.mkdir(exist_ok=True)
        gitignore = p.parent / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text("*\n", encoding="utf-8")
        tmp = p.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"schema": _CACHE_SCHEMA, "version": __version__, "files": entries}),
            encoding="utf-8",
        )
        tmp.replace(p)
    except OSError:
        pass  # caching is an optimisation only


# ------------------------------------------------------------------- building
def build_index(
    root: Path,
    cfg: Config,
    overrides: dict[str, str | None] | None = None,
    use_cache: bool = True,
) -> ProjectIndex:
    """Index the project at `root`.

    `overrides` maps repo-relative paths to replacement source (or None to drop the
    file). It is used to build the index of the *base* revision for diffs.
    """
    root = root.resolve()
    files = list_files(root, cfg)
    overrides = overrides or {}
    for path, src in overrides.items():
        if src is not None and path not in files:
            files.append(path)
    py_files = [f for f in files if f.endswith(".py") and overrides.get(f, "") is not None]
    roots = detect_source_roots(root, py_files, cfg)
    index = ProjectIndex(root=root, config=cfg, source_roots=roots)

    cache = _load_cache(root) if use_cache and not overrides else {}
    new_cache: dict = {}

    for rel in py_files:
        if rel in overrides:
            source = overrides[rel] or ""
        else:
            try:
                raw = (root / rel).read_bytes()
            except OSError:
                continue
            if len(raw) > cfg.max_file_bytes:
                continue
            source = raw.decode("utf-8", errors="replace")
        name = module_name_for(rel, roots)
        if not name:
            continue
        digest = hashlib.sha1(source.encode("utf-8", errors="replace")).hexdigest()
        cached = cache.get(rel)
        if cached and cached.get("sha") == digest:
            mod = _module_from_dict(cached["module"])
        else:
            mod = parse_module(source, rel, name, is_test=cfg.is_test(rel))
        if not overrides:
            new_cache[rel] = {"sha": digest, "module": _module_to_dict(mod)}
        if name in index.modules and not rel.endswith("__init__.py"):
            # Same dotted name in two places (e.g. tests/ vs src/); keep the source one.
            if index.modules[name].is_test and not mod.is_test:
                index.modules[name] = mod
        else:
            index.modules[name] = mod
        index.by_path[rel] = mod

    # Namespace packages (no __init__.py) are covered too: the first segment is enough.
    index.top_packages = {name.split(".")[0] for name in index.modules}

    for rel in files:
        if Path(rel).suffix in _CONFIG_SUFFIXES or Path(rel).name in ("setup.cfg", "Procfile", "Dockerfile"):
            index.text_files.append(rel)
            try:
                if (root / rel).stat().st_size > cfg.max_file_bytes:
                    continue
                text = (root / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            index.config_refs.update(_CONFIG_IDENT_RE.findall(text))

    if use_cache and not overrides:
        _save_cache(root, new_cache)
    return index
