"""What changed: added lines per file, new files, and the base version of each file."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class GitError(RuntimeError):
    pass


def _run(root: Path, *args: str, check: bool = True) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError(f"git {' '.join(args)} failed: {exc}") from exc
    if check and proc.returncode != 0:
        raise GitError(proc.stderr.strip() or f"git {' '.join(args)} exited {proc.returncode}")
    return proc.stdout


@dataclass
class ChangeSet:
    base: str | None
    # path -> added line numbers; a new file maps to every line in it
    added_lines: dict[str, set[int]] = field(default_factory=dict)
    new_files: set[str] = field(default_factory=set)
    deleted_files: set[str] = field(default_factory=set)
    renamed_from: dict[str, str] = field(default_factory=dict)  # new path -> old path
    base_sources: dict[str, str | None] = field(default_factory=dict)  # path at base (None = absent)

    @property
    def changed_files(self) -> list[str]:
        return sorted(self.added_lines)

    def touches(self, path: str, start: int, end: int) -> bool:
        lines = self.added_lines.get(path)
        if not lines:
            return False
        return any(start <= ln <= end for ln in lines)

    def is_new_line(self, path: str, line: int) -> bool:
        return line in self.added_lines.get(path, set())


def is_git_repo(root: Path) -> bool:
    try:
        return _run(root, "rev-parse", "--is-inside-work-tree").strip() == "true"
    except GitError:
        return False


def has_commits(root: Path) -> bool:
    try:
        _run(root, "rev-parse", "--verify", "HEAD")
        return True
    except GitError:
        return False


def resolve_base(root: Path, base: str | None, merge_base: bool = True) -> str | None:
    """Pick the revision to diff against. None means "everything is new"."""
    if base is None:
        return "HEAD" if has_commits(root) else None
    try:
        _run(root, "rev-parse", "--verify", f"{base}^{{commit}}")
    except GitError as exc:
        raise GitError(f"unknown base revision {base!r}") from exc
    if merge_base and has_commits(root):
        try:
            mb = _run(root, "merge-base", base, "HEAD").strip()
            if mb:
                return mb
        except GitError:
            pass
    return base


def _file_lines(root: Path, rel: str) -> set[int]:
    try:
        n = (root / rel).read_text(encoding="utf-8", errors="replace").count("\n") + 1
    except OSError:
        return set()
    return set(range(1, n + 1))


def collect_changes(root: Path, base: str | None, only_python: bool = True) -> ChangeSet:
    root = root.resolve()
    cs = ChangeSet(base=base)

    def keep(p: str) -> bool:
        return p.endswith(".py") or not only_python

    if base is None:
        # No history: treat every tracked or untracked file as new.
        listed = _run(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", check=False)
        for p in filter(None, listed.split("\0")):
            if keep(p) and (root / p).is_file():
                cs.added_lines[p] = _file_lines(root, p)
                cs.new_files.add(p)
                cs.base_sources[p] = None
        return cs

    diff = _run(root, "diff", "--no-color", "--no-ext-diff", "--unified=0", "-M", base, "--")
    current: str | None = None
    old_path: str | None = None
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            current, old_path = None, None
        elif line.startswith("--- "):
            old_path = None if line[4:] == "/dev/null" else line[6:]
        elif line.startswith("+++ "):
            path = line[4:]
            if path == "/dev/null":
                if old_path and keep(old_path):
                    cs.deleted_files.add(old_path)
                current = None
                continue
            current = path[2:]
            if not keep(current):
                current = None
                continue
            cs.added_lines.setdefault(current, set())
            if old_path is None:
                cs.new_files.add(current)
            elif old_path != current:
                cs.renamed_from[current] = old_path
        elif current and line.startswith("@@"):
            m = _HUNK_RE.match(line)
            if m:
                start = int(m.group(1))
                count = int(m.group(2)) if m.group(2) is not None else 1
                cs.added_lines[current].update(range(start, start + count))

    untracked = _run(root, "ls-files", "-z", "--others", "--exclude-standard", check=False)
    for p in filter(None, untracked.split("\0")):
        if keep(p) and (root / p).is_file():
            cs.added_lines[p] = _file_lines(root, p)
            cs.new_files.add(p)

    for path in list(cs.added_lines):
        if path in cs.new_files:
            cs.base_sources[path] = None
            continue
        old = cs.renamed_from.get(path, path)
        try:
            cs.base_sources[path] = _run(root, "show", f"{base}:{old}")
        except GitError:
            cs.base_sources[path] = None
            cs.new_files.add(path)
    for path in cs.deleted_files:
        try:
            cs.base_sources[path] = _run(root, "show", f"{base}:{path}")
        except GitError:
            cs.base_sources[path] = None
    return cs


def changes_for_files(root: Path, files: list[str]) -> ChangeSet:
    """Without git: treat the given files as entirely new code."""
    cs = ChangeSet(base=None)
    for f in files:
        rel = Path(f).resolve().relative_to(root.resolve()).as_posix() if Path(f).is_absolute() else Path(f).as_posix()
        cs.added_lines[rel] = _file_lines(root, rel)
        cs.new_files.add(rel)
        cs.base_sources[rel] = None
    return cs
