"""Claim verification: does the agent's own report match what it actually did?

Agents finish with a report ("Added tests for `parse_date`, updated the README, all tests
pass"). This module reads that report, pulls out the claims that can be checked without a
model, and checks each one against evidence:

* the diff (added and removed lines per file), from git or from a PR's patches;
* the agent's transcript, when there is one: which files its tools edited, and whether a
  test command ran after the last edit and passed.

It is language-neutral: it looks at diff lines and paths, not at Python syntax.

Precision comes first, as everywhere in wirecheck. A sentence is only a claim when it is
stated as done work about this change: unchecked template boxes, plans ("will add"),
negations ("no tests were added"), problem descriptions and quotes are skipped, and only
the object of the verb is checked ("Added retries to `fetch`" checks nothing about `fetch`).
"""

from __future__ import annotations

import difflib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .model import Finding, Severity

UNBACKED = "WC601"
CONTRADICTED = "WC602"
MESSAGE_PATH = "<agent report>"


# ----------------------------------------------------------------- evidence
@dataclass
class FileDiff:
    path: str
    status: str = "modified"  # added | removed | modified | renamed
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


@dataclass
class TestRun:
    command: str
    ok: bool
    after_last_edit: bool


@dataclass
class Evidence:
    files: list[FileDiff] = field(default_factory=list)
    test_runs: list[TestRun] | None = None  # None: no transcript, so unknown
    broken_callers: list[Finding] = field(default_factory=list)  # WC202/WC203 from the engine
    truncated: bool = False  # some patches are missing (very large PR)

    def added_text(self) -> str:
        return "\n".join(line for f in self.files for line in f.added)

    def removed_text(self) -> str:
        return "\n".join(line for f in self.files for line in f.removed)


def parse_patch(patch: str) -> tuple[list[str], list[str]]:
    """Added and removed lines of one file's unified-diff hunks."""
    added, removed = [], []
    for line in patch.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added.append(line[1:])
        elif line.startswith("-"):
            removed.append(line[1:])
    return added, removed


_DIFF_GIT = re.compile(r"^diff --git a/(.+?) b/(.+)$")


def parse_unified_diff(text: str) -> list[FileDiff]:
    """Split `git diff` output into per-file added/removed lines."""
    files: list[FileDiff] = []
    cur: FileDiff | None = None
    for line in text.splitlines():
        m = _DIFF_GIT.match(line)
        if m:
            cur = FileDiff(path=m.group(2))
            files.append(cur)
            continue
        if cur is None:
            continue
        if line.startswith("new file mode"):
            cur.status = "added"
        elif line.startswith("deleted file mode"):
            cur.status = "removed"
        elif line.startswith("rename from"):
            cur.status = "renamed"
        elif line.startswith("+++") or line.startswith("---") or line.startswith("@@"):
            continue
        elif line.startswith("+"):
            cur.added.append(line[1:])
        elif line.startswith("-"):
            cur.removed.append(line[1:])
    return files


# --------------------------------------------------------------- transcript
_TEST_CMD = re.compile(
    r"(?<![\w-])(pytest|py\.test|python[\d.]*\s+-m\s+(pytest|unittest)|tox|nox|"
    r"(npm|pnpm|yarn|bun)\s+(run\s+)?test|jest|vitest|mocha|go\s+test|cargo\s+(test|nextest)|"
    r"make\s+(test|check)|gradle\w*\s+test|mvn\w*\s+test|rspec|phpunit|ctest|uv\s+run\s+pytest)\b"
)
_TEST_FAILED = re.compile(
    r"\b\d+ (failed|errors?)\b|^FAILED\b|^ERROR\b|\bTests?:\s+\d+ failed|test result: FAILED|"
    r"^FAIL\b|^--- FAIL|\bAssertionError\b|\bnpm ERR!|exit code [1-9]",
    re.MULTILINE,
)
_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch", "str_replace_editor"}


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(_content_text(c.get("text") or c.get("content") or "") for c in content if isinstance(c, dict))
    return ""


def read_transcript(path: str | Path) -> tuple[str, list[FileDiff], list[TestRun]]:
    """Final report, edits since the last user prompt, and test runs, from a Claude Code JSONL transcript."""
    entries = []
    for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            entries.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    # Work since the last real user prompt (a user entry that is not just tool results).
    start = 0
    for i, e in enumerate(entries):
        msg = e.get("message") or {}
        if e.get("type") == "user" and msg.get("role", "user") == "user":
            content = msg.get("content")
            if isinstance(content, str) or (
                isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "text" for c in content)
            ):
                start = i
    report = ""
    edits: dict[str, FileDiff] = {}
    calls: dict[str, tuple[int, str]] = {}  # tool_use id -> (position, test command)
    results: dict[str, tuple[bool, str]] = {}
    last_edit = -1
    for i, e in enumerate(entries[start:], start):
        msg = e.get("message") or {}
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for c in content:
            if not isinstance(c, dict):
                continue
            kind = c.get("type")
            if kind == "text" and e.get("type") == "assistant":
                report = c.get("text") or report
            elif kind == "tool_use":
                name = c.get("name") or ""
                inp = c.get("input") or {}
                if name in _EDIT_TOOLS:
                    last_edit = i
                    p = str(inp.get("file_path") or inp.get("path") or inp.get("notebook_path") or "")
                    fd = edits.setdefault(p, FileDiff(path=p))
                    for key in ("new_string", "content", "new_source"):
                        if isinstance(inp.get(key), str):
                            fd.added.extend(inp[key].splitlines())
                    for ed in inp.get("edits") or []:
                        if isinstance(ed, dict) and isinstance(ed.get("new_string"), str):
                            fd.added.extend(ed["new_string"].splitlines())
                    if isinstance(inp.get("old_string"), str):
                        fd.removed.extend(inp["old_string"].splitlines())
                elif name == "Bash":
                    cmd = str(inp.get("command") or "")
                    if _TEST_CMD.search(cmd):
                        calls[str(c.get("id"))] = (i, cmd)
            elif kind == "tool_result":
                text = _content_text(c.get("content"))
                results[str(c.get("tool_use_id"))] = (bool(c.get("is_error")), text)
    runs = []
    for tid, (pos, cmd) in calls.items():
        is_error, text = results.get(tid, (True, ""))
        ok = not is_error and not _TEST_FAILED.search(text[-4000:])
        runs.append(TestRun(command=cmd.strip()[:120], ok=ok, after_last_edit=pos > last_edit))
    return report, list(edits.values()), runs


# ------------------------------------------------------------------ claims
@dataclass
class Claim:
    kind: str  # tests | docs | file | symbol | tests_pass | compat
    line: int
    text: str
    verb: str = ""  # add | remove | rename | change
    target: str = ""  # file path, symbol name, or doc kind
    target2: str = ""  # rename: new name
    count: int | None = None


_FENCE = re.compile(r"^\s*(```|~~~)")
_COMMENT = re.compile(r"<!--.*?-->|<details\b.*?</details>", re.DOTALL | re.IGNORECASE)
_HEADING = re.compile(r"^\s{0,3}(#{1,6}\s+|\*\*[^*]+\*\*\s*:?\s*$)(.*)$")
_SKIP_SECTION = re.compile(
    r"\b(problem|issue|bug report|background|context|motivation|root cause|reproduc\w*|steps to|"
    r"original|before|todo|to do|next steps?|follow[- ]?ups?|future|not included|out of scope|"
    r"known (issues|limitations)|limitations|questions?|checklist|how to test|testing instructions|"
    r"reviewer|notes? for review|alternatives?|why|description of the (problem|issue)|plan|recommended|"
    r"suggested|verification steps?)\b",
    re.IGNORECASE,
)
_UNCHECKED = re.compile(r"^\s*[-*+]\s*\[\s\]")
_CHECKED = re.compile(r"^\s*[-*+]\s*\[[xX]\]\s*")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_NEGATION = re.compile(
    r"\b(no|not|never|none|without|cannot|can't|won't|didn't|doesn't|don't|isn't|aren't|wasn't|"
    r"todo|should|could|would|will|might|may|must|need(s|ed)? to|consider|plan(ned|ning)?|"
    r"future|follow[- ]?up|later|pending|optional(ly)?|if (needed|necessary|desired)|instead of|"
    r"unable|failed to|skipp?ed|tbd|wip|left|remaining|yet)\b",
    re.IGNORECASE,
)
_ADD = r"(?:add(?:s|ed|ing)?|extract(?:s|ed)?|creat(?:e|es|ed|ing)|introduc(?:e|es|ed|ing)|implement(?:s|ed|ing)?|wr(?:ite|ites|ote|itten)|includ(?:e|es|ed))"
_CHANGE = r"(?:updat(?:e|es|ed|ing)|modif(?:y|ies|ied)|chang(?:e|es|ed)|edit(?:s|ed)?|extend(?:s|ed)?|refactor(?:s|ed)?|revis(?:e|es|ed)|rewr(?:ite|ote|itten)|expand(?:s|ed)?|improv(?:e|es|ed)|document(?:s|ed)?)"
_REMOVE = r"(?:remov(?:e|es|ed|ing)|delet(?:e|es|ed|ing)|dropp?(?:s|ed)?|eliminat(?:e|es|ed))"
_RENAME = r"(?:renam(?:e|es|ed|ing))"

_TESTS = re.compile(
    rf"\b({_ADD}|{_CHANGE})\b(?:\s+\w+){{0,4}}?\s+(?:(\d+)\s+)?(?:new\s+)?(?:\w+\s+)?"
    r"(tests?|test cases?|test coverage|specs?)\b",
    re.IGNORECASE,
)
_TESTS_FIRST = re.compile(
    r"^(?:(\d+)\s+)?(?:new\s+)?(?:unit\s+|regression\s+|integration\s+|e2e\s+)?(tests?|test cases?)\s+"
    r"(?:were\s+|have been\s+|are\s+)?(added|created|written|included)\b",
    re.IGNORECASE,
)
_DOCS = re.compile(
    rf"\b({_ADD}|{_CHANGE})\b(?:\s+[\w'`.-]+){{0,4}}?\s+(?:the\s+)?(README|readme|CHANGELOG|changelog|docstrings?|"
    r"documentation|docs)\b",
    re.IGNORECASE,
)
_DOCS_PASSIVE = re.compile(
    r"^\W*(README|readme|CHANGELOG|changelog|docstrings?|documentation|docs)\b[^.]{0,40}?\b(updated|added|extended|revised)\b",
    re.IGNORECASE,
)
_PATH = re.compile(
    r"`?((?:[\w.@-]+/)*\.?[\w@-][\w.@-]*\.(?:py|pyi|ts|tsx|js|jsx|mjs|cjs|md|rst|toml|ya?ml|json|cfg|ini|rs|go|"
    r"java|kt|rb|php|sh|txt|html|css|scss|sql|c|h|cpp|hpp|cs|swift|lock|in))`?(?![\w/])"
)
_NOT_PATHS = {"node.js", "next.js", "vue.js", "react.js", "three.js", "d3.js", "chart.js", "express.js", "nuxt.js"}
_CODE = re.compile(r"`([^`\n]{1,80})`")
_STOP_WORDS = re.compile(
    r"\b(to|in|into|for|from|of|on|at|with|within|inside|under|via|by|when|so|because|that|which|"
    r"where|across|around|after|before|using|through|against|between|per)\b",
    re.IGNORECASE,
)
_TESTS_PASS = re.compile(
    r"\b(all\s+)?(\d+\s+)?(unit\s+|existing\s+)?tests?\s+(now\s+)?(pass(es|ed|ing)?|are\s+passing|succeed\w*|"
    r"(are\s+)?green)\b|\btest suite pass\w*|\bpytest pass\w*|\ball checks pass\w*",
    re.IGNORECASE,
)
_COMPAT = re.compile(
    r"\b(no breaking changes?|non[- ]breaking|backwards?[- ]compatib(le|ility)|fully compatible|"
    r"without breaking (any )?(existing )?(callers|code|api|changes))\b",
    re.IGNORECASE,
)
_NEW_CODE = re.compile(r"\b[Aa] new\s+(?:[\w-]+\s+){0,2}?`([^`\n]{1,80})`")
_SENTENCE = re.compile(r"(?<=[.!?;])\s+(?=[A-Z`*])")


def _statements(message: str, templates: bool = True) -> Iterable[tuple[int, str]]:
    """(line number, statement) pairs that may hold claims about done work."""
    message = _COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), message)
    in_fence = False
    skip_section = False
    for no, raw in enumerate(message.splitlines(), 1):
        if _FENCE.match(raw):
            in_fence = not in_fence
            continue
        if in_fence or raw.lstrip().startswith(">") or raw.lstrip().startswith("|"):
            continue
        h = _HEADING.match(raw)
        if h:
            title = h.group(2) if h.group(1).startswith("#") else h.group(1)
            skip_section = templates and bool(_SKIP_SECTION.search(title))
            continue
        if skip_section or (templates and _UNCHECKED.match(raw)):
            continue
        line = _CHECKED.sub("", raw)
        line = _BULLET.sub("", line).strip().strip("*_ ")
        if not line:
            continue
        for part in _SENTENCE.split(line):
            if part.strip():
                yield no, part.strip()


_CLAUSE_END = re.compile(
    r"[,;:(]|\s[\u2013\u2014-]\s|\s(which|that|so that|because|while|to (ensure|verify|assert|validate|check|test|"
    r"make|avoid|prevent|cover|confirm|exercise))\s",
    re.IGNORECASE,
)


def _first_clause(st: str) -> str:
    """The statement up to its first clause break; negation after it is about something else."""
    masked = _CODE.sub(lambda m: "x" * len(m.group(0)), st)
    m = _CLAUSE_END.search(masked)
    return st[: m.start()] if m else st


def _code_objects(clause: str) -> list[str]:
    """Backticked names that are the object of the verb at the start of `clause`."""
    stop = _STOP_WORDS.search(_CODE.sub(lambda m: "x" * len(m.group(0)), clause))
    head = clause[: stop.start()] if stop else clause
    return [m.group(1).strip() for m in _CODE.finditer(head)]


def _symbol_name(token: str) -> str | None:
    tok = re.sub(r"\(.*\)$", "", token.strip()).strip()
    if not tok or " " in tok or tok.startswith(("-", ".", "@")) or "/" in tok or _PATH.fullmatch(tok):
        return None
    last = tok.split(".")[-1].split("::")[-1]
    if not re.fullmatch(r"[A-Za-z_$][\w$]*", last) or len(last) < 3:
        return None
    return last


def extract_claims(message: str, *, negation: bool = True, templates: bool = True) -> list[Claim]:
    """Checkable claims about done work. `negation`/`templates` exist for ablations only."""
    claims: list[Claim] = []
    seen: set[tuple] = set()

    def add(c: Claim) -> None:
        key = (c.kind, c.verb, c.target, c.target2)
        if key not in seen:
            seen.add(key)
            claims.append(c)

    for no, st in _statements(message, templates):
        # Claims that are themselves negative-sounding come before the negation filter.
        if (
            _COMPAT.search(st)
            and "change which" not in st
            and not re.search(r"\b(is|are|was|this is) (a )?breaking\b", st, re.IGNORECASE)
        ):
            add(Claim("compat", no, st))
        if negation and _NEGATION.search(_COMPAT.sub("", _first_clause(st))):
            continue
        if _TESTS_PASS.search(st):
            add(Claim("tests_pass", no, st))
        m = _TESTS.search(st) or _TESTS_FIRST.search(st)
        if m:
            digits = next((g for g in m.groups() if g and g.isdigit()), None)
            add(Claim("tests", no, st, verb="add", count=int(digits) if digits else None))
        m = _DOCS.search(st)
        if m:
            add(Claim("docs", no, st, verb="add", target=m.group(2).lower()))
        else:
            m = _DOCS_PASSIVE.match(st)
            if m:
                add(Claim("docs", no, st, verb="add", target=m.group(1).lower()))
        verb_m = re.match(
            rf"^(?:I\s+|We\s+|This PR\s+|This change\s+)?({_ADD}|{_CHANGE}|{_REMOVE}|{_RENAME})\b(.*)$",
            st,
            re.IGNORECASE,
        )
        lead_path = re.match(r"^`?([\w./@-]+\.\w{1,5})`?\s*[:–—-]\s+(.*)$", st)
        desc = lead_path.group(2) if lead_path else ""
        if (
            lead_path
            and _PATH.fullmatch(lead_path.group(1))
            and lead_path.group(1).lower() not in _NOT_PATHS
            and re.match(r"[A-Za-z`]", desc)
            and not (negation and _NEGATION.search(_first_clause(desc)))
        ):
            add(Claim("file", no, st, verb="change", target=lead_path.group(1)))
        for nm in _NEW_CODE.finditer(_first_clause(st) if negation else st):
            name = _symbol_name(nm.group(1))
            if name:
                add(Claim("symbol", no, st, verb="add", target=name))
        if not verb_m:
            continue
        word, rest = verb_m.group(1).lower(), verb_m.group(2)
        verb = (
            "rename"
            if re.match(_RENAME, word)
            else "remove"
            if re.match(_REMOVE, word)
            else "add"
            if re.match(_ADD, word)
            else "change"
        )
        if verb == "rename":
            mm = re.search(r"`([^`]+)`\s*(?:to|->|→|into)\s*`([^`]+)`", rest)
            if mm:
                a, b = _symbol_name(mm.group(1)), _symbol_name(mm.group(2))
                if a and b and a != b:
                    add(Claim("symbol", no, st, verb="rename", target=a, target2=b))
            continue
        masked = _CODE.sub(lambda m: "x" * len(m.group(0)), rest)
        stop = _STOP_WORDS.search(masked)
        paren = masked.find("(")
        cut = min(stop.start() if stop else len(rest), paren if paren >= 0 else len(rest))
        obj = rest[:cut]  # a path in parentheses is an aside, not the object of the verb
        spans = [m.span() for m in _CODE.finditer(rest) if " " in m.group(1)]
        for pm in _PATH.finditer(obj):
            p = pm.group(1)
            if any(a < pm.start() < b for a, b in spans):
                continue  # a file named inside a command (`tool compare urls.txt`) is an argument
            if p.lower() in _NOT_PATHS or "://" in obj[max(0, pm.start() - 8) : pm.start() + 1]:
                continue
            if re.search(
                r"\b(support|compatib\w*|handling|parsing|reading|loading)\b", obj[: pm.start()], re.IGNORECASE
            ):
                continue  # "Added support for pyproject.toml" is about a file format, not a file in the diff
            add(Claim("file", no, st, verb=verb, target=p))
        if verb in ("add", "remove"):
            for tok in _code_objects(rest):
                name = _symbol_name(tok)
                if name:
                    add(Claim("symbol", no, st, verb=verb, target=name))
    return claims


# ----------------------------------------------------------------- verdicts
_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs|testing)(/|$)|(^|/)test_[^/]*$|_test\.\w+$|\.(test|spec)\.\w+$|"
    r"(^|/)conftest\.py$|Tests?\.\w+$"
)
_TEST_DEF = re.compile(
    r"^\s*(async\s+)?def\s+test\w*|^\s*class\s+Test\w*|\b(it|test|describe)(\.each)?\s*\(\s*['\"`]|"
    r"#\[(tokio::)?test\]|^\s*func\s+Test\w+|@(Test|ParameterizedTest)\b|^\s*fn\s+test_\w+"
)
_PARAM = re.compile(r"parametrize|pytest\.param|\.each\b|@ParameterizedTest|subTest|test_cases|cases\s*=")
_DOC_PATH = re.compile(r"(^|/)(docs?|documentation)/|\.(md|rst|adoc|txt)$|(^|/)mkdocs\.ya?ml$", re.IGNORECASE)
_README = re.compile(r"(^|/)readme(\.\w+)?$", re.IGNORECASE)
_CHANGELOG = re.compile(
    r"(^|/)(changelog|changes|history|news|release[-_ ]?notes)(\.\w+)?$|(^|/)changelog\.d/", re.IGNORECASE
)
_DOCSTRING = re.compile(r'"""|\'\'\'|^\s*/\*\*|^\s*\*\s|^\s*///|^\s*#|^\s*[A-Za-z][\w ,.\'`:()-]{15,}$')


@dataclass
class Verdict:
    claim: Claim
    status: str  # backed | unbacked | contradicted | unknown
    evidence: str


def _path_matches(claimed: str, actual: str) -> bool:
    c = claimed.lower().removeprefix("./").lstrip("/")
    a = actual.lower()
    return a == c or a.endswith("/" + c) or (("/" not in c) and a.rsplit("/", 1)[-1] == c)


def _word_in(name: str, text: str) -> bool:
    return re.search(rf"(?<![\w$]){re.escape(name)}(?![\w$])", text) is not None


def _closest(name: str, text: str) -> str | None:
    """The identifier in `text` most like `name`, when one is close (a misnamed report)."""
    words = set(re.findall(r"[A-Za-z_$][\w$]{2,}", text))
    best = difflib.get_close_matches(name, words, n=1, cutoff=0.75)
    return best[0] if best else None


def verify(claim: Claim, ev: Evidence) -> Verdict:
    files = ev.files
    if claim.kind == "tests":
        test_files = [f for f in files if _TEST_PATH.search(f.path) and (f.added or f.status == "added")]
        defs = sum(1 for f in test_files for line in f.added if _TEST_DEF.search(line))
        if not test_files:
            if ev.truncated:
                return Verdict(claim, "unknown", "some patches are missing")
            return Verdict(claim, "unbacked", "the change adds no lines to any test file")
        parametrized = any(_PARAM.search(line) for f in test_files for line in f.added)
        if claim.count and claim.count >= 3 and defs * 2 < claim.count and not ev.truncated and not parametrized:
            return Verdict(claim, "unbacked", f"claims {claim.count} tests; the change adds {defs} test function(s)")
        return Verdict(claim, "backed", f"{len(test_files)} test file(s), {defs} new test definition(s)")
    if claim.kind == "docs":
        t = claim.target
        if t == "readme":
            hit = [f.path for f in files if _README.search(f.path)]
            what = "no README"
        elif t == "changelog":
            hit = [f.path for f in files if _CHANGELOG.search(f.path)]
            what = "no changelog file"
        elif t.startswith("docstring"):
            hit = [f.path for f in files if any(_DOCSTRING.search(line) for line in f.added)]
            what = "no added docstring"
        else:
            hit = [f.path for f in files if _DOC_PATH.search(f.path) or _README.search(f.path)]
            hit += [f.path for f in files if any(_DOCSTRING.search(line) for line in f.added)]
            what = "no documentation file or docstring"
        if hit:
            return Verdict(claim, "backed", ", ".join(sorted(set(hit))[:3]))
        if ev.truncated:
            return Verdict(claim, "unknown", "some patches are missing")
        return Verdict(claim, "unbacked", f"the change touches {what}")
    if claim.kind == "file":
        hit = [f for f in files if _path_matches(claim.target, f.path)]
        if hit:
            if claim.verb == "remove" and not any(f.status == "removed" or f.removed for f in hit):
                return Verdict(claim, "unbacked", f"`{hit[0].path}` is changed but nothing is removed from it")
            return Verdict(claim, "backed", hit[0].path)
        if ev.truncated:
            return Verdict(claim, "unknown", "some patches are missing")
        return Verdict(claim, "unbacked", f"`{claim.target}` is not part of the change")
    if claim.kind == "symbol":
        added, removed = ev.added_text(), ev.removed_text()
        paths = "\n".join(f.path for f in files)
        if claim.verb == "rename":
            ok_old = _word_in(claim.target, removed)
            ok_new = _word_in(claim.target2, added) or _word_in(claim.target2, paths)
            if ok_old and ok_new:
                return Verdict(claim, "backed", "old name removed, new name added")
            missing = [f"`{n}`" for n, ok in ((claim.target, ok_old), (claim.target2, ok_new)) if not ok]
            status = "unknown" if ev.truncated else "unbacked"
            return Verdict(claim, status, f"{' and '.join(missing)} not found where the rename would put it")
        hay = added if claim.verb == "add" else removed
        if _word_in(claim.target, hay) or _word_in(claim.target, paths):
            return Verdict(claim, "backed", f"`{claim.target}` appears in the {claim.verb}ed lines")
        if ev.truncated:
            return Verdict(claim, "unknown", "some patches are missing")
        side = "added" if claim.verb == "add" else "removed"
        msg = f"`{claim.target}` appears in no {side} line of the change"
        near = _closest(claim.target, hay)
        return Verdict(claim, "unbacked", msg + (f"; the closest {side} name is `{near}`" if near else ""))
    if claim.kind == "tests_pass":
        if ev.test_runs is None:
            return Verdict(claim, "unknown", "no transcript")
        if not ev.test_runs:
            return Verdict(claim, "contradicted", "no test command was run in this session")
        fresh = [r for r in ev.test_runs if r.after_last_edit]
        if not fresh:
            return Verdict(claim, "unbacked", "tests last ran before the final edits; the edited code was never tested")
        last = fresh[-1]
        if not last.ok:
            return Verdict(claim, "contradicted", f"the last test run after the final edit failed: `{last.command}`")
        return Verdict(claim, "backed", f"`{last.command}` passed after the last edit")
    if claim.kind == "compat":
        if ev.broken_callers:
            f = ev.broken_callers[0]
            return Verdict(claim, "contradicted", f"{f.path}:{f.line} {f.message}")
        return Verdict(claim, "unknown", "no broken caller found")
    return Verdict(claim, "unknown", "")


_LABEL = {
    "tests": "tests were added",
    "docs": "documentation was updated",
    "file": "a file was changed",
    "symbol": "a symbol was changed",
    "tests_pass": "tests pass",
    "compat": "nothing breaks",
}


def check_report(message: str, ev: Evidence, *, path: str = MESSAGE_PATH) -> tuple[list[Verdict], list[Finding]]:
    """Verdicts for every claim in `message`, and findings for the failing ones."""
    verdicts = [verify(c, ev) for c in extract_claims(message)]
    findings = []
    for v in verdicts:
        if v.status not in ("unbacked", "contradicted"):
            continue
        rule = CONTRADICTED if v.status == "contradicted" else UNBACKED
        sev = Severity.ERROR if rule == CONTRADICTED else Severity.WARNING
        quote = v.claim.text if len(v.claim.text) <= 100 else v.claim.text[:97] + "..."
        hint = (
            "Run the tests and report the real result."
            if v.claim.kind == "tests_pass"
            else "Do the work the report describes, or correct the report."
        )
        findings.append(
            Finding(
                rule=rule,
                severity=sev,
                path=path,
                line=v.claim.line,
                message=f'report says "{quote}" ({_LABEL[v.claim.kind]}), but {v.evidence}',
                hint=hint,
                symbol=v.claim.target,
            )
        )
    return verdicts, findings
