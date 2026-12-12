"""Pure helpers that turn AST nodes into the facts the contract checks need.

Kept separate from the visitor in ``pyparse`` so each fact can be tested on its own:
parameter specs, annotation types, class membership, local receiver types, stub
bodies, test assertions and give-up markers.
"""

from __future__ import annotations

import ast
import re

from .model import CallSite, ClassInfo, ParamSpec

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef

DATACLASS_DECORATORS = {
    "dataclass",
    "dataclasses.dataclass",
    "attr.s",
    "attr.attrs",
    "attrs.define",
    "attrs.frozen",
    "attrs.mutable",
    "attr.define",
    "attr.frozen",
    "define",
    "frozen",
    "mutable",
    "pydantic.dataclasses.dataclass",
}
TUPLE_LIKE_BASES = {"NamedTuple", "typing.NamedTuple", "TypedDict", "typing.TypedDict", "typing_extensions.TypedDict"}
# Class decorators that do not add attributes we cannot see.
HARMLESS_CLASS_DECORATORS = DATACLASS_DECORATORS | {
    "total_ordering",
    "functools.total_ordering",
    "unique",
    "enum.unique",
    "final",
    "typing.final",
    "runtime_checkable",
    "typing.runtime_checkable",
    "deprecated",
    "typing_extensions.deprecated",
    "warnings.deprecated",
}

_GIVE_UP_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("TODO", re.compile(r"(?<![A-Za-z])(?:TODO|FIXME)(?![A-Za-z])", re.IGNORECASE)),
    ("XXX/HACK", re.compile(r"(?<![A-Za-z])(?:XXX|HACK)(?![A-Za-z])")),
    (
        "in a real implementation",
        re.compile(
            r"\bin a (?:real|production|full|complete|proper) "
            r"(?:implementation|app|application|system|scenario|world|project|environment|setting|codebase)\b",
            re.IGNORECASE,
        ),
    ),
    ("for simplicity", re.compile(r"\bfor (?:simplicity|brevity|the sake of simplicity)\b", re.IGNORECASE)),
    ("simplified", re.compile(r"\bsimplified (?:version|implementation|logic|example|approach)\b", re.IGNORECASE)),
    (
        "placeholder",
        re.compile(
            r"\b(?:this is (?:just |only )?a|as a|temporary|stub|dummy) place-?holder\b"
            r"|\bplace-?holder (?:implementation|logic|code|function|method|values?|data|response|for now|until)\b"
            r"|^\W*place-?holder\b(?! text| for the| for user)",
            re.IGNORECASE,
        ),
    ),
    (
        "mock data",
        re.compile(r"\b(?:mock|dummy|fake|sample) (?:data|implementation|response|values?|results?)\b", re.IGNORECASE),
    ),
    ("not implemented", re.compile(r"\bnot (?:yet )?implemented\b", re.IGNORECASE)),
    ("implement later", re.compile(r"\bimplement (?:this|me|later|here)\b", re.IGNORECASE)),
    (
        "you would implement",
        re.compile(
            r"\byou (?:would|will|should|may|might|can) (?:need to |want to )?(?:implement|replace|add|plug in)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "replace with real",
        re.compile(r"\breplace (?:this |it )?with (?:the |a |an |your )?(?:real|actual|proper)\b", re.IGNORECASE),
    ),
    ("hardcoded for now", re.compile(r"\bhard-?coded (?:for now|temporarily)\b", re.IGNORECASE)),
    (
        "existing code elided",
        re.compile(r"(?:\.\.\.|…)\s*\(?\s*(?:existing|rest of(?: the)?|remaining|other|previous) code", re.IGNORECASE),
    ),
    (
        "rest unchanged",
        re.compile(
            r"\brest of (?:the )?(?:code|file|function|implementation) (?:remains|stays|is) (?:the same|unchanged)\b",
            re.IGNORECASE,
        ),
    ),
]

_SKIP_NAMES = ("skip", "skipif", "skipIf", "skipUnless", "xfail", "expectedFailure")


def dotted(node: ast.AST | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        inner = dotted(node.value)
        return f"{inner}.{node.attr}" if inner else ""
    return ""


def param_spec(args: ast.arguments) -> ParamSpec:
    positional = [a.arg for a in args.posonlyargs + args.args]
    n_defaults = len(args.defaults)
    kwonly = [a.arg for a in args.kwonlyargs]
    kwonly_required = [a.arg for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d is None]
    return ParamSpec(
        positional=positional,
        n_required=len(positional) - n_defaults,
        posonly=len(args.posonlyargs),
        kwonly=kwonly,
        kwonly_required=kwonly_required,
        vararg=args.vararg is not None,
        varkw=args.kwarg is not None,
    )


def annotation_type(node: ast.expr | None) -> str:
    """The single class an annotation names, as written, or "" when it is not one class."""
    if node is None:
        return ""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return annotation_type(ast.parse(node.value, mode="eval").body)
        except SyntaxError:
            return ""
    if isinstance(node, (ast.Name, ast.Attribute)):
        name = dotted(node)
        return "" if name in ("None", "Any", "typing.Any", "object") else name
    if isinstance(node, ast.Subscript):
        head = dotted(node.value)
        if head in ("Optional", "typing.Optional"):
            return annotation_type(node.slice)
        if head in ("Annotated", "typing.Annotated", "typing_extensions.Annotated") and isinstance(
            node.slice, ast.Tuple
        ):
            return annotation_type(node.slice.elts[0]) if node.slice.elts else ""
        return ""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        left, right = node.left, node.right
        if isinstance(right, ast.Constant) and right.value is None:
            return annotation_type(left)
        if isinstance(left, ast.Constant) and left.value is None:
            return annotation_type(right)
    return ""


def constructor_type(value: ast.expr | None) -> str:
    """`Foo(...)` or `pkg.Foo(...)` → "Foo"/"pkg.Foo" when it looks like a class call."""
    if isinstance(value, ast.Await):
        return ""
    if isinstance(value, ast.Call):
        name = dotted(value.func)
        last = name.rsplit(".", 1)[-1]
        if name and last[:1].isupper() and not last.isupper():
            return name
    return ""


def call_site(node: ast.Call) -> CallSite:
    return CallSite(
        line=node.lineno,
        nargs=sum(1 for a in node.args if not isinstance(a, ast.Starred)),
        kwnames=[k.arg for k in node.keywords if k.arg],
        star=any(isinstance(a, ast.Starred) for a in node.args),
        kwstar=any(k.arg is None for k in node.keywords),
    )


def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return body[1:]
    return body


def stub_kind(node: FunctionNode) -> str:
    """Non-empty when the function body is a placeholder."""
    body = _strip_docstring(node.body)
    if not body:
        return "docstring"
    if len(body) != 1:
        return ""
    stmt = body[0]
    if isinstance(stmt, ast.Pass):
        return "pass"
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
        return "ellipsis"
    if isinstance(stmt, ast.Raise) and stmt.exc is not None:
        exc = stmt.exc.func if isinstance(stmt.exc, ast.Call) else stmt.exc
        if dotted(exc) in ("NotImplementedError", "builtins.NotImplementedError"):
            return "not-implemented"
    return ""


def _walk_own(nodes: list[ast.stmt]):
    """Walk statements without descending into nested functions, classes or lambdas."""
    stack: list[ast.AST] = list(reversed(nodes))
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            stack.append(child)


def test_facts(node: FunctionNode) -> tuple[int, list[str]]:
    """(number of meaningful assertions, skip / xfail markers) for a test function."""
    skips = []
    for deco in node.decorator_list:
        name = dotted(deco.func if isinstance(deco, ast.Call) else deco)
        if name.rsplit(".", 1)[-1] in _SKIP_NAMES:
            skips.append(name)
    asserts = 0
    for sub in _walk_own(node.body):
        if isinstance(sub, ast.Assert):
            test = sub.test
            if isinstance(test, ast.Constant) and bool(test.value):
                continue  # `assert True` proves nothing
            asserts += 1
        elif isinstance(sub, ast.Call):
            name = dotted(sub.func)
            last = name.rsplit(".", 1)[-1]
            if last in ("skip", "skipTest", "xfail"):
                skips.append(name or last)
            elif last.startswith("assert") or last in ("raises", "warns", "fail", "expect"):
                asserts += 1
        elif isinstance(sub, ast.withitem):
            pass
    return asserts, skips


def class_info(node: ast.ClassDef) -> ClassInfo:
    """Collect every member a class visibly defines, and whether that list can be trusted."""
    info = ClassInfo(
        name=node.name,
        line=node.lineno,
        bases=[dotted(b) or "?" for b in node.bases],
        decorators=[dotted(d.func if isinstance(d, ast.Call) else d) for d in node.decorator_list],
    )
    if any(k.arg == "metaclass" for k in node.keywords):
        info.dynamic = True
    if any(d not in HARMLESS_CLASS_DECORATORS for d in info.decorators):
        info.dynamic = True
    info.dataclass_like = any(d in DATACLASS_DECORATORS for d in info.decorators) or any(
        b in TUPLE_LIKE_BASES for b in info.bases
    )
    candidates: dict[str, set[str]] = {}

    for stmt in node.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            decos = {dotted(d.func if isinstance(d, ast.Call) else d) for d in stmt.decorator_list}
            if "staticmethod" in decos:
                kind = "static"
            elif "classmethod" in decos:
                kind = "class"
            elif (
                "property" in decos
                or "cached_property" in decos
                or "functools.cached_property" in decos
                or any(d.endswith((".setter", ".getter", ".deleter")) for d in decos)
            ):
                kind = "property"
            else:
                kind = "instance"
            if stmt.name in info.methods and info.method_kinds.get(stmt.name) == "property":
                kind = "property"
            info.methods[stmt.name] = param_spec(stmt.args)
            info.method_kinds[stmt.name] = kind
            _collect_self_stores(stmt, info, candidates)
        elif isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        info.class_attrs.add(n.id)
                        if n.id == "__slots__":
                            info.instance_attrs.update(_string_elts(stmt.value))
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            name = stmt.target.id
            info.class_attrs.add(name)
            ann = dotted(stmt.annotation.value) if isinstance(stmt.annotation, ast.Subscript) else ""
            if ann not in ("ClassVar", "typing.ClassVar"):
                info.fields.append(name)
            t = annotation_type(stmt.annotation)
            if t:
                candidates.setdefault(name, set()).add(t)
        elif isinstance(stmt, ast.ClassDef):
            info.class_attrs.add(stmt.name)
        elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for alias in stmt.names:
                info.class_attrs.add((alias.asname or alias.name).split(".")[0])
        else:
            for n in ast.walk(stmt):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                    info.class_attrs.add(n.id)
    if "__getattr__" in info.methods or "__getattribute__" in info.methods:
        info.dynamic = True
    for attr, types in candidates.items():
        if len(types) == 1 and (only := next(iter(types))):
            info.attr_types[attr] = only
    return info


def _string_elts(value: ast.expr) -> set[str]:
    if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
        return {e.value for e in value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return {value.value}
    return set()


def _collect_self_stores(func: FunctionNode, info: ClassInfo, candidates: dict[str, set[str]]) -> None:
    params = func.args.posonlyargs + func.args.args
    if not params:
        return
    decos = {dotted(d) for d in func.decorator_list}
    if "staticmethod" in decos:
        return
    me = params[0].arg
    param_types = {a.arg: annotation_type(a.annotation) for a in params + func.args.kwonlyargs}
    for sub in ast.walk(func):
        if isinstance(sub, ast.Call):
            name = dotted(sub.func)
            if name in ("setattr", "vars", "object.__setattr__") and sub.args and dotted(sub.args[0]) == me:
                info.dynamic = True
        elif isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and sub.value.id == me:
            if sub.attr == "__dict__":
                info.dynamic = True
            if isinstance(sub.ctx, (ast.Store, ast.Del)):
                info.instance_attrs.add(sub.attr)
        if isinstance(sub, ast.Assign):
            for t in sub.targets:
                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == me:
                    typ = constructor_type(sub.value)
                    if not typ and isinstance(sub.value, ast.Name):
                        typ = param_types.get(sub.value.id, "")
                    candidates.setdefault(t.attr, set()).add(typ)
        elif isinstance(sub, ast.AnnAssign):
            t = sub.target
            if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == me:
                candidates.setdefault(t.attr, set()).add(annotation_type(sub.annotation))


def local_types(func: FunctionNode | None, body: list[ast.stmt], self_type: str = "") -> dict[str, str]:
    """Receiver types for names bound in one scope. "" marks a name whose type is unknown.

    A name gets a type only when every binding in the scope agrees: an annotation, or
    an assignment from a class call. Anything else (loops, tuple unpacking, other calls)
    makes it unknown, so the checks stay silent about it.
    """
    seen: dict[str, set[str]] = {}

    def bind(name: str, typ: str) -> None:
        seen.setdefault(name, set()).add(typ)

    if func is not None:
        params = func.args.posonlyargs + func.args.args
        decos = {dotted(d) for d in func.decorator_list}
        for i, a in enumerate(params + func.args.kwonlyargs):
            if i == 0 and self_type and "staticmethod" not in decos and a in params:
                bind(a.arg, self_type)
            else:
                bind(a.arg, annotation_type(a.annotation))
        for extra in (func.args.vararg, func.args.kwarg):
            if extra is not None:
                bind(extra.arg, "")
    for node in _walk_own(body):
        if isinstance(node, ast.Assign):
            typ = constructor_type(node.value)
            for t in node.targets:
                if isinstance(t, ast.Name):
                    bind(t.id, typ)
                else:
                    for n in ast.walk(t):
                        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                            bind(n.id, "")
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            bind(node.target.id, annotation_type(node.annotation))
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            for n in ast.walk(node.target):
                if isinstance(n, ast.Name):
                    bind(n.id, "")
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            for n in ast.walk(node.optional_vars):
                if isinstance(n, ast.Name):
                    bind(n.id, "")
        elif isinstance(node, ast.NamedExpr):
            bind(node.target.id, constructor_type(node.value))
        elif isinstance(node, (ast.AugAssign,)) and isinstance(node.target, ast.Name):
            bind(node.target.id, "")
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bind(node.name, "")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bind((alias.asname or alias.name).split(".")[0], "")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for n in node.names:
                bind(n, "")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bind(node.name, "")
    return {name: (next(iter(types)) if len(types) == 1 else "") for name, types in seen.items()}


def give_up_markers(text: str) -> list[str]:
    return [label for label, rx in _GIVE_UP_PATTERNS if rx.search(text)]


def is_test_special_case(node: ast.AST) -> bool:
    """`os.environ.get("PYTEST_CURRENT_TEST")`, `"pytest" in sys.modules` and friends."""
    if isinstance(node, ast.Constant) and node.value == "PYTEST_CURRENT_TEST":
        return True
    if isinstance(node, ast.Compare):
        consts = {
            n.value for n in [node.left, *node.comparators] if isinstance(n, ast.Constant) and isinstance(n.value, str)
        }
        attrs = {dotted(n) for n in [node.left, *node.comparators]}
        if consts & {"pytest", "_pytest", "unittest", "nose"} and any(
            a.endswith(("sys.modules", "sys.argv")) or a in ("modules", "argv") for a in attrs if a
        ):
            return True
        if any(
            isinstance(n, ast.Subscript) and dotted(n.value).endswith("sys.argv")
            for n in [node.left, *node.comparators]
        ) and consts & {"pytest", "test"}:
            return True
    return False
