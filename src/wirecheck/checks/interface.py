"""Interface contracts (WC2xx): calls must fit signatures, and changes must not strand callers."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from ..index import ProjectIndex, Ref, _signature_trusted
from ..model import CallSite, Finding, Module, ParamSpec, Severity, Symbol
from . import CheckContext, bound_spec, did_you_mean, finding, signature_hint


@dataclass
class Target:
    """A resolved callable and how a call site binds to it."""

    label: str  # human name, e.g. "create_user" or "UserRepo.get"
    spec: ParamSpec
    skip_first: bool
    mode: str  # "call" | "fields" | "none"
    sym: Symbol | None
    fq: str  # identity used to match changed definitions


def _function_target(idx: ProjectIndex, ref: Ref) -> Target | None:
    mod = idx.resolve(ref.module)
    sym = mod.symbols.get(ref.qual) if mod else None
    if sym is None or sym.params is None or not _signature_trusted(sym):
        return None
    return Target(ref.qual, sym.params, False, "call", sym, ref.fq)


def _class_target(idx: ProjectIndex, ref: Ref) -> Target | None:
    got = idx.constructor_spec(ref.fq)
    if got is None:
        return None
    spec, mode = got
    mod, info = idx.class_info(ref.fq)  # type: ignore[misc]
    owner = idx.lookup_member_owner(ref.fq, "__init__") if mode == "init" else None
    sym = None
    if owner is not None:
        o_mod, o_info = idx.class_info(owner)  # type: ignore[misc]
        sym = o_mod.symbols.get(f"{o_info.name}.__init__")
    if mode == "init":
        return Target(info.name, spec, True, "call", sym, f"{owner}.__init__" if owner else ref.fq)
    return Target(info.name, spec, False, mode, mod.symbols.get(info.name), ref.fq)


def _method_target(idx: ProjectIndex, class_fq: str, name: str, via_instance: bool) -> Target | None:
    got = idx.method_spec(class_fq, name)
    if got is None:
        return None
    owner, spec, kind, sym = got
    if kind == "property":
        return None
    skip = kind == "class" or (kind == "instance" and via_instance)
    owner_name = owner.rsplit(".", 1)[-1]
    return Target(f"{owner_name}.{name}", spec, skip, "call", sym, f"{owner}.{name}")


def resolve_name_call(idx: ProjectIndex, m: Module, callee: str) -> Target | None:
    """What `callee(...)` calls, when it is a project callable with a trustworthy signature."""
    ref = idx.resolve_dotted(m, callee)
    if ref is None:
        return None
    if ref.kind == "function":
        return _function_target(idx, ref)
    if ref.kind == "class":
        return _class_target(idx, ref)
    if ref.kind == "method":
        class_fq = ref.fq.rsplit(".", 1)[0]
        return _method_target(idx, class_fq, ref.fq.rsplit(".", 1)[1], via_instance=False)
    return None


def bind_problem(target: Target, call: CallSite, spec: ParamSpec | None = None) -> str | None:
    """Why `call` cannot bind to `target` (optionally against another spec), or None."""
    spec = spec or target.spec
    if not call.checkable:
        return None
    if target.mode == "none":
        if call.nargs or call.kwnames:
            return "takes no arguments"
        return None
    if target.mode == "fields":
        unknown = [k for k in call.kwnames if k not in spec.positional and not spec.varkw]
        return f"has no field `{unknown[0]}`" if unknown else None
    return spec.bind_error(call.nargs, call.kwnames, skip_first=target.skip_first)


def _call_targets(ctx: CheckContext, m: Module) -> Iterator[tuple[CallSite, Target]]:
    idx = ctx.index
    for nc in m.name_calls:
        if not nc.call.checkable:
            continue
        target = resolve_name_call(idx, m, nc.callee)
        if target is not None:
            yield nc.call, target
    for acc in m.member_accesses:
        if acc.call is None or not acc.call.checkable:
            continue
        cls = idx.resolve_type(m, acc.type_expr)
        if cls is None:
            continue
        target = _method_target(idx, cls, acc.attr, via_instance=True)
        if target is not None:
            yield acc.call, target


def bad_calls(ctx: CheckContext) -> Iterator[Finding]:
    """WC201: new calls to project callables with arguments they do not accept."""
    for m in ctx.changed_modules():
        for call, target in _call_targets(ctx, m):
            if not ctx.is_new_line(m, call.line):
                continue
            problem = bind_problem(target, call)
            if problem is None:
                continue
            hint = "Signature: " + signature_hint(target.label, _display_spec(target), target.sym)
            if "has no parameter" in problem or "has no field" in problem:
                bad = problem.split("`")[1]
                names = target.spec.positional[1 if target.skip_first else 0 :] + target.spec.kwonly
                close = did_you_mean(bad, names)
                if close:
                    hint = f"{close} {hint}"
            yield finding("WC201", Severity.ERROR, m, call.line, f"`{target.label}(...)` {problem}", hint, target.fq)


def _display_spec(target: Target) -> ParamSpec:
    return bound_spec(target.spec, target.skip_first)


def _changed_signatures(ctx: CheckContext) -> dict[str, tuple[ParamSpec, Symbol]]:
    """fq of every callable whose parameters changed -> (old spec, new symbol)."""
    out: dict[str, tuple[ParamSpec, Symbol]] = {}
    for m in ctx.changed_modules():
        base = ctx.base_modules.get(m.path)
        if base is None:
            continue
        for qual, sym in m.symbols.items():
            old = base.symbols.get(qual)
            if old is None or old.params is None or sym.params is None or old.params == sym.params:
                continue
            out[f"{m.name}.{qual}"] = (old.params, sym)
    return out


def broken_callers(ctx: CheckContext) -> Iterator[Finding]:
    """WC202: existing call sites that no longer fit a signature the change edited."""
    changed = _changed_signatures(ctx)
    if not changed:
        return
    wanted = {fq.rsplit(".", 1)[-1] for fq in changed} | {
        fq.rsplit(".", 2)[-2] for fq in changed if fq.endswith(".__init__")
    }
    idx = ctx.index
    for m in idx.by_path.values():
        if m.parse_error:
            continue
        for call, target in _call_targets_filtered(ctx, m, wanted):
            if target.fq not in changed or ctx.is_new_line(m, call.line):
                continue
            old_spec, new_sym = changed[target.fq]
            new_problem = bind_problem(target, call)
            if new_problem is None or bind_problem(target, call, old_spec) is not None:
                continue
            yield finding(
                "WC202",
                Severity.ERROR,
                m,
                call.line,
                f"this call to `{target.label}` no longer fits its changed signature: {new_problem}",
                f"Update this call, or keep the old parameters. New signature: "
                f"{signature_hint(target.label, _display_spec(target), new_sym)}",
                target.fq,
            )


def _call_targets_filtered(ctx: CheckContext, m: Module, names: set[str]) -> Iterator[tuple[CallSite, Target]]:
    idx = ctx.index
    for nc in m.name_calls:
        if nc.call.checkable and nc.callee.rsplit(".", 1)[-1] in names:
            target = resolve_name_call(idx, m, nc.callee)
            if target is not None:
                yield nc.call, target
    for acc in m.member_accesses:
        if acc.call is not None and acc.call.checkable and acc.attr in names:
            cls = idx.resolve_type(m, acc.type_expr)
            if cls is not None:
                target = _method_target(idx, cls, acc.attr, via_instance=True)
                if target is not None:
                    yield acc.call, target


def dangling_references(ctx: CheckContext) -> Iterator[Finding]:
    """WC203: removed or renamed symbols and modules that other code still uses."""
    idx = ctx.index
    gone: dict[str, dict[str, str]] = {}  # module name -> {removed name: new name or ""}
    for path in ctx.changes.changed_files:
        m = idx.by_path.get(path)
        if m is None or m.parse_error:
            continue
        removed = {
            s.name: ctx.renamed_to(path, s)
            for s in ctx.removed_symbols(path)
            if "." not in s.qualname and idx.module_defines(m, s.name) is False
        }
        if removed:
            gone[m.name] = removed
    deleted_modules = {}
    for path in ctx.changes.deleted_files:
        base = ctx.base_modules.get(path)
        if base is not None and base.name not in idx.modules:
            deleted_modules[base.name] = path
    if not gone and not deleted_modules:
        return
    for m in idx.by_path.values():
        if m.parse_error:
            continue
        yield from _dangling_in_module(ctx, m, gone, deleted_modules)


def _dangling_in_module(
    ctx: CheckContext, m: Module, gone: dict[str, dict[str, str]], deleted: dict[str, str]
) -> Iterator[Finding]:
    for imp in m.imports:
        if ctx.is_new_line(m, imp.line) or imp.in_try:
            continue
        full = f"{imp.module}.{imp.name}" if imp.name and imp.name != "*" else imp.module
        for dead, path in deleted.items():
            if imp.module == dead or full == dead or imp.module.startswith(dead + "."):
                yield finding(
                    "WC203",
                    Severity.ERROR,
                    m,
                    imp.line,
                    f"imports `{dead}`, which this change deletes ({path})",
                    "Remove or redirect this import.",
                    dead,
                )
        removed = gone.get(imp.module, {})
        if imp.name and imp.name in removed:
            yield _dangling(m, imp.line, imp.module, imp.name, removed[imp.name])
    own = gone.get(m.name, {})
    aliases = {imp.alias: imp.module if imp.name is None else f"{imp.module}.{imp.name}" for imp in m.imports}
    reported: set[tuple[int, str]] = set()
    for ref in m.attr_refs:
        target = aliases.get(ref.base)
        if target not in gone or ref.attr not in gone[target] or ctx.is_new_line(m, ref.line):
            continue
        if (ref.line, ref.attr) not in reported:
            reported.add((ref.line, ref.attr))
            yield _dangling(m, ref.line, target, ref.attr, gone[target][ref.attr])
    if own:
        for use in m.name_loads:
            if use.name not in own or use.name in m.bound_names or ctx.is_new_line(m, use.line):
                continue
            if (use.line, use.name) not in reported:
                reported.add((use.line, use.name))
                yield _dangling(m, use.line, m.name, use.name, own[use.name])


def _dangling(m: Module, line: int, module: str, name: str, new_name: str) -> Finding:
    if new_name:
        msg = f"uses `{module}.{name}`, which this change renamed to `{new_name}`"
        hint = f"Use `{new_name}` here."
    else:
        msg = f"uses `{module}.{name}`, which this change removes"
        hint = "Update this reference, or keep the removed definition."
    return finding("WC203", Severity.ERROR, m, line, msg, hint, f"{module}.{name}")


RULES = {"WC201": bad_calls, "WC202": broken_callers, "WC203": dangling_references}
