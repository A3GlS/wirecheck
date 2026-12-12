"""The public engine: mine the repository's contracts and judge a change against them."""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import gitdiff
from .checks import CheckContext, build_base_modules, run_checks
from .config import Config, load_config
from .conventions import Conventions, find_hubs, mine
from .deps import DependencyOracle
from .gitdiff import ChangeSet
from .index import ProjectIndex, build_index, list_files
from .model import Finding, Severity

# Rules cheap and local enough to run after every single edit.
FAST_RULES: set[str] = {"WC100", "WC101", "WC102", "WC103", "WC104", "WC105", "WC201", "WC401", "WC402", "WC404"}
_MIN_HISTORY_COMMITS = 20


@dataclass
class CheckResult:
    """The outcome of one `run_check`."""

    root: Path
    base: str | None
    findings: list[Finding]
    files_checked: list[str]
    duration_s: float
    stats: dict = field(default_factory=dict)
    contracts: Conventions = field(default_factory=Conventions)

    def failed(self, fail_on: Severity) -> bool:
        """True when any finding is at least as severe as `fail_on`."""
        return any(f.severity.rank >= fail_on.rank for f in self.findings)

    def counts(self) -> dict[str, int]:
        out = {"error": 0, "warning": 0, "info": 0}
        for f in self.findings:
            out[f.severity.value] += 1
        return out


def _project_root(root: Path) -> Path:
    root = Path(root).resolve()
    if gitdiff.is_git_repo(root):
        try:
            return gitdiff.toplevel(root)
        except gitdiff.GitError:
            return root
    return root


def _touched_paths(root: Path, changes: ChangeSet, staged: bool) -> set[str]:
    """Every path the change touches, of any file type (for co-change checks)."""
    out = set(changes.changed_files) | set(changes.deleted_files)
    if changes.base is None:
        return out
    args = ["git", "-C", str(root), "diff", "--name-only", "-z", "--no-renames"]
    if staged:
        args.append("--cached")
    args.append(changes.base)
    try:
        listed = subprocess.run(args, capture_output=True, check=True, timeout=120).stdout
        out |= {p.decode("utf-8", "surrogateescape") for p in listed.split(b"\0") if p}
        if not staged:
            untracked = subprocess.run(
                ["git", "-C", str(root), "ls-files", "-z", "--others", "--exclude-standard"],
                capture_output=True,
                check=True,
                timeout=120,
            ).stdout
            out |= {p.decode("utf-8", "surrogateescape") for p in untracked.split(b"\0") if p}
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def _collect(
    root: Path, cfg: Config, base: str | None, staged: bool, paths: list[str] | None, files: list[str] | None
) -> tuple[ChangeSet, bool]:
    """The change set and whether git was usable."""
    if files is not None:
        missing = missing_files(root, files)
        if missing:
            raise ValueError("--files: no such file: " + ", ".join(missing))
        return gitdiff.changes_for_files(root, files), False
    if not gitdiff.is_git_repo(root):
        listed = [p for p in list_files(root, cfg) if p.endswith(".py")]
        if paths is not None:
            listed = [p for p in listed if any(p == q or p.startswith(q.rstrip("/") + "/") for q in paths)]
        return gitdiff.changes_for_files(root, listed), False
    resolved = gitdiff.resolve_base(root, base)
    return gitdiff.collect_changes(root, resolved, staged=staged, paths=paths), True


def missing_files(root: Path, files: list[str]) -> list[str]:
    """The given files that do not exist (relative paths are taken from the repository root)."""
    return [f for f in files if not (Path(f) if Path(f).is_absolute() else root / f).is_file()]


def _history_loader(root: Path, use_cache: bool):
    def load():
        try:
            from .history import mine_history
        except ImportError:  # pragma: no cover - history is an optional component
            return None
        try:
            hist = mine_history(root, use_cache=use_cache)
        except Exception:  # noqa: BLE001 - history is advisory; never fail the gate on it
            return None
        return hist if hist.commits_used >= _MIN_HISTORY_COMMITS else None

    return load


def mine_contracts(
    root: Path, config: Config | None = None, use_cache: bool = True
) -> tuple[ProjectIndex, Conventions]:
    """Index the project and mine its contracts, without judging any change."""
    root = _project_root(root)
    cfg = config or load_config(root)
    index = build_index(root, cfg, use_cache=use_cache)
    index.save_cache()
    # Contracts describe the committed project: files that are new in the working tree
    # (often the agent's own work in progress) must not dilute them.
    pending: set[str] = set()
    if gitdiff.is_git_repo(root) and gitdiff.has_commits(root):
        try:
            pending = set(gitdiff.collect_changes(root, "HEAD").new_files)
        except gitdiff.GitError:
            pending = set()
    contracts = mine(index, pending)
    contracts.hubs = find_hubs(index, pending)
    return index, contracts


def run_check(
    root: Path,
    base: str | None = None,
    *,
    staged: bool = False,
    paths: list[str] | None = None,
    files: list[str] | None = None,
    rules: set[str] | None = None,
    config: Config | None = None,
    use_cache: bool = True,
) -> CheckResult:
    """Judge the change in `root` (working tree vs `base`, the index, or explicit files)."""
    started = time.perf_counter()
    root = _project_root(root)
    cfg = config or load_config(root)
    changes, has_git = _collect(root, cfg, base, staged, paths, files)
    overrides = {p: src for p, src in changes.current_sources.items() if src is not None} if staged else {}
    index = build_index(root, cfg, overrides=overrides or None, use_cache=use_cache)
    changed = set(changes.changed_files)
    contracts = mine(index, exclude_paths=changed)
    ctx = CheckContext(
        index=index,
        changes=changes,
        contracts=contracts,
        deps=DependencyOracle(root, index.top_packages, cfg.known_packages, manifest_dirs=index.manifests),
        base_modules=build_base_modules(index, changes),
        hubs=find_hubs(index, set(changes.new_files)),
        history_loader=_history_loader(root, use_cache) if has_git else None,
        touched=_touched_paths(root, changes, staged) if has_git else None,
    )
    contracts.hubs = ctx.hubs
    findings = run_checks(ctx, rules) if changed or changes.deleted_files else []
    index.save_cache()
    stats = dict(index.stats)
    stats.update({"changed_files": len(changed), "deleted_files": len(changes.deleted_files)})
    return CheckResult(
        root=root,
        base=changes.base,
        findings=findings,
        files_checked=sorted(changed),
        duration_s=round(time.perf_counter() - started, 4),
        stats=stats,
        contracts=contracts,
    )
