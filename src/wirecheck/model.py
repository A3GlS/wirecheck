"""Core data model: what wirecheck knows about a project."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"

    @property
    def rank(self) -> int:
        return {"error": 3, "warning": 2, "info": 1}[self.value]


@dataclass
class Symbol:
    """A definition: function, class, method or module-level constant."""

    name: str
    qualname: str  # e.g. "Client.send" or "helper"
    kind: str  # "function" | "class" | "method" | "constant" | "variable"
    module: str  # dotted module name
    path: str  # repo-relative posix path
    line: int
    end_line: int
    decorators: list[str] = field(default_factory=list)
    bases: list[str] = field(default_factory=list)
    signature: str = ""
    arg_count: int = 0
    has_docstring: bool = False
    annotated: bool = False
    body_hash: str = ""  # structural hash of the body, names normalised
    body_size: int = 0  # number of AST statements in the body

    @property
    def is_dunder(self) -> bool:
        return self.name.startswith("__") and self.name.endswith("__")

    @property
    def is_private(self) -> bool:
        return self.name.startswith("_") and not self.is_dunder


@dataclass
class ImportRef:
    """One imported binding."""

    module: str  # absolute dotted module that is imported from / imported
    name: str | None  # name imported from module (None for `import x`)
    alias: str  # local binding name
    line: int
    level: int = 0  # relative import level (0 = absolute)
    is_star: bool = False
    in_try: bool = False  # inside try/except (optional dependency)
    type_checking: bool = False  # inside `if TYPE_CHECKING:`


@dataclass
class AttrRef:
    base: str  # local name the attribute is read from
    attr: str
    line: int


@dataclass
class NameUse:
    name: str
    line: int


@dataclass
class Module:
    path: str
    name: str  # dotted module name
    is_package: bool = False  # __init__.py
    is_test: bool = False
    is_entry: bool = False  # has `if __name__ == "__main__"`
    parse_error: str | None = None
    symbols: dict[str, Symbol] = field(default_factory=dict)  # qualname -> Symbol
    imports: list[ImportRef] = field(default_factory=list)
    attr_refs: list[AttrRef] = field(default_factory=list)
    name_loads: list[NameUse] = field(default_factory=list)
    bound_names: set[str] = field(default_factory=set)  # every name bound anywhere in the module
    top_bound: set[str] = field(default_factory=set)  # names bound at module level
    referenced_names: set[str] = field(default_factory=set)  # every identifier read (names and attrs)
    string_refs: set[str] = field(default_factory=set)  # identifiers mentioned inside string constants
    dunder_all: list[str] | None = None
    has_star_import: bool = False
    has_module_getattr: bool = False
    dynamic_imports: bool = False  # importlib / pkgutil / __import__ usage
    uses_logging: bool = False
    print_calls: list[int] = field(default_factory=list)
    bare_excepts: list[int] = field(default_factory=list)
    suppressions: dict[int, set[str]] = field(default_factory=dict)  # line -> rule ids ("*" = all)
    lines: int = 0

    def top_level(self) -> list[Symbol]:
        return [s for s in self.symbols.values() if "." not in s.qualname]


@dataclass
class Finding:
    rule: str
    severity: Severity
    path: str
    line: int
    message: str
    hint: str = ""
    symbol: str = ""

    def to_dict(self) -> dict:
        return {
            "rule": self.rule,
            "severity": self.severity.value,
            "path": self.path,
            "line": self.line,
            "message": self.message,
            "hint": self.hint,
            "symbol": self.symbol,
        }
