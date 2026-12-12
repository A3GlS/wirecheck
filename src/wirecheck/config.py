"""Configuration: `[tool.wirecheck]` in pyproject.toml, or a `.wirecheck.toml` file."""

from __future__ import annotations

import fnmatch
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .model import Severity

DEFAULT_EXCLUDE = [
    ".git/*",
    "*/.git/*",
    ".venv/*",
    "venv/*",
    "*/.venv/*",
    "*/venv/*",
    "env/*",
    ".tox/*",
    ".nox/*",
    "build/*",
    "dist/*",
    "*/node_modules/*",
    "node_modules/*",
    "*.egg-info/*",
    "*/__pycache__/*",
    ".wirecheck/*",
    "site-packages/*",
    "*/site-packages/*",
]

# Files that frameworks or tools load by convention: never "unwired".
DEFAULT_ENTRY_GLOBS = [
    "setup.py",
    "noxfile.py",
    "tasks.py",
    "fabfile.py",
    "manage.py",
    "conftest.py",
    "*/conftest.py",
    "docs/*",
    "doc/*",
    "*/migrations/*",
    "*/__main__.py",
    "__main__.py",
    "scripts/*",
    "script/*",
    "bin/*",
    "tools/*",
    "examples/*",
    "example/*",
    "benchmarks/*",
    "bench/*",
    "*/management/commands/*",
    "*/alembic/versions/*",
    "alembic/versions/*",
    "*/settings.py",
    "*/settings/*",
    "*/wsgi.py",
    "*/asgi.py",
    "*/urls.py",
    "*/admin.py",
    "*/apps.py",
    "*/models.py",
    "*/signals.py",
    "*/templatetags/*",
    "*/plugins/*",
    "*/hooks/*",
]

DEFAULT_TEST_GLOBS = [
    "tests/*",
    "test/*",
    "*/tests/*",
    "*/test/*",
    "test_*.py",
    "*/test_*.py",
    "*_test.py",
    "*/*_test.py",
    "conftest.py",
    "*/conftest.py",
    "testing/*",
]

ALL_RULES = {
    "WC101": "unresolved-import",
    "WC102": "unknown-package",
    "WC103": "unresolved-attribute",
    "WC104": "undefined-name",
    "WC201": "orphan-symbol",
    "WC202": "unwired-module",
    "WC203": "missed-registration",
    "WC204": "orphan-method",
    "WC301": "duplicate-helper",
    "WC302": "reinvented-helper",
    "WC401": "naming-drift",
    "WC402": "print-in-logging-codebase",
    "WC403": "import-style-drift",
    "WC404": "bare-except-drift",
    "WC405": "missing-test",
    "WC406": "docstring-drift",
    "WC407": "type-hint-drift",
}


def match_any(path: str, globs: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, g) for g in globs)


@dataclass
class Config:
    root: Path
    source_roots: list[str] = field(default_factory=list)  # empty = auto-detect
    exclude: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE))
    entry_globs: list[str] = field(default_factory=lambda: list(DEFAULT_ENTRY_GLOBS))
    test_globs: list[str] = field(default_factory=lambda: list(DEFAULT_TEST_GLOBS))
    disable: set[str] = field(default_factory=set)
    severity: dict[str, Severity] = field(default_factory=dict)
    fail_on: Severity = Severity.ERROR
    min_confidence: float = 0.8  # how consistent a convention must be before drift is reported
    min_support: int = 8  # how many examples a convention needs before it is trusted
    decorated_is_wired: bool = True  # a decorator usually registers a function somewhere
    known_packages: set[str] = field(default_factory=set)  # import names to always accept
    max_file_bytes: int = 1_500_000

    def is_excluded(self, rel: str) -> bool:
        return match_any(rel, self.exclude)

    def is_test(self, rel: str) -> bool:
        return match_any(rel, self.test_globs)

    def is_entry(self, rel: str) -> bool:
        return match_any(rel, self.entry_globs)

    def rule_enabled(self, rule: str) -> bool:
        return rule not in self.disable and ALL_RULES.get(rule, "") not in self.disable


def _apply(cfg: Config, data: dict) -> None:
    if "source_roots" in data:
        cfg.source_roots = [str(p).strip("/") or "." for p in data["source_roots"]]
    if "exclude" in data:
        cfg.exclude = list(DEFAULT_EXCLUDE) + list(data["exclude"])
    if "entry_points" in data:
        cfg.entry_globs = list(DEFAULT_ENTRY_GLOBS) + list(data["entry_points"])
    if "tests" in data:
        cfg.test_globs = list(DEFAULT_TEST_GLOBS) + list(data["tests"])
    if "disable" in data:
        cfg.disable = {str(r).upper() if str(r).upper().startswith("WC") else str(r) for r in data["disable"]}
    if "severity" in data:
        cfg.severity = {str(k).upper(): Severity(str(v).lower()) for k, v in data["severity"].items()}
    if "fail_on" in data:
        cfg.fail_on = Severity(str(data["fail_on"]).lower())
    if "min_confidence" in data:
        cfg.min_confidence = float(data["min_confidence"])
    if "min_support" in data:
        cfg.min_support = int(data["min_support"])
    if "decorated_is_wired" in data:
        cfg.decorated_is_wired = bool(data["decorated_is_wired"])
    if "known_packages" in data:
        cfg.known_packages = {str(p) for p in data["known_packages"]}


def load_config(root: Path) -> Config:
    cfg = Config(root=root)
    dedicated = root / ".wirecheck.toml"
    pyproject = root / "pyproject.toml"
    try:
        if dedicated.is_file():
            _apply(cfg, tomllib.loads(dedicated.read_text(encoding="utf-8")))
        elif pyproject.is_file():
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            _apply(cfg, data.get("tool", {}).get("wirecheck", {}))
    except (tomllib.TOMLDecodeError, ValueError, OSError) as exc:
        raise SystemExit(f"wirecheck: could not read configuration: {exc}") from exc
    return cfg
