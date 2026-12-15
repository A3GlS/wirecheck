"""Claim verification (WC601 unbacked-claim, WC602 contradicted-claim)."""

from __future__ import annotations

import json

from helpers_repo import Repo, findings_for
from wirecheck import claims as C


def ev(*files: C.FileDiff, **kw) -> C.Evidence:
    return C.Evidence(files=list(files), **kw)


def kinds(message: str) -> list[tuple[str, str, str]]:
    return [(c.kind, c.verb, c.target) for c in C.extract_claims(message)]


def bad(message: str, evidence: C.Evidence) -> list[str]:
    return [f.rule for f in C.check_report(message, evidence)[1]]


SRC = C.FileDiff("app/users.py", added=["def get_user(uid):", "    return db.get(uid)"])
TEST = C.FileDiff("tests/test_users.py", status="added", added=["def test_get_user():", "    assert get_user(1)"])


# ------------------------------------------------------------- extraction
def test_extracts_the_common_claims():
    msg = """
## Summary
- Added `get_user` to `app/users.py`
- Added unit tests for the lookup
- Updated the README with usage
- Removed the `legacy_lookup` helper
- Renamed `fetch` to `fetch_user`
All tests pass.
"""
    got = kinds(msg)
    assert ("symbol", "add", "get_user") in got
    assert ("tests", "add", "") in got
    assert ("docs", "add", "readme") in got
    assert ("symbol", "remove", "legacy_lookup") in got
    assert ("symbol", "rename", "fetch") in got
    assert ("tests_pass", "", "") in got


def test_only_the_object_of_the_verb_is_a_claim():
    # `fetch_data` already exists: adding retries *to* it says nothing about it being new.
    assert kinds("Added retries to `fetch_data`") == []


def test_negations_plans_and_unchecked_boxes_are_not_claims():
    msg = """
- No tests were added
- We should add docs later
- [ ] Added tests that prove the fix
- TODO: update the README
"""
    assert kinds(msg) == []


def test_negation_after_the_first_clause_does_not_hide_the_claim():
    assert ("tests", "add", "") in kinds("Added tests to verify there is no premature stop")


def test_problem_sections_quotes_code_and_details_are_skipped():
    msg = """
## Problem
Added `ghost` caused a crash.
> Added `quoted` in the issue
```
Added `in_code`
```
<details><summary>Original prompt</summary>
Added `in_prompt`
</details>
"""
    assert kinds(msg) == []


def test_files_named_inside_commands_are_arguments_not_claims():
    assert kinds("Adds `tool compare urls.txt [--against URL]` to the CLI") == []


def test_dotfiles_and_bullet_paths():
    got = kinds("- `.github/workflows/ci.yml` - CI workflow\n- Add .pre-commit-config.yaml")
    assert ("file", "change", ".github/workflows/ci.yml") in got
    assert ("file", "add", ".pre-commit-config.yaml") in got


def test_template_type_of_change_box_is_not_a_compat_claim():
    assert kinds("- [x] Bug fix (non-breaking change which fixes an issue)") == []


def test_held_out_false_alarm_patterns_stay_silent():
    # From the held-out run (bench/results/claims_heldout.md): a negated file bullet, a tool
    # result, a file named in an aside, and a recommended test plan.
    msg = """
- `update_docu_links.py` - no changes (existing sources)
- `scripts/lint.py`: 0 errors, 0 warnings.
- Added `docs/memory.md` capturing the flow (logs, MEMORY.md promotion).

**Recommended Test Plan:**
2. Create test cases that reproduce each bug
"""
    assert kinds(msg) == [("file", "add", "docs/memory.md")]


# ---------------------------------------------------------------- verdicts
def test_backed_claims_are_silent():
    msg = "- Added `get_user`\n- Added tests for `get_user`\n- Updated `app/users.py`"
    assert bad(msg, ev(SRC, TEST)) == []


def test_tests_claimed_but_no_test_file_changed():
    assert bad("Added comprehensive unit tests.", ev(SRC)) == ["WC601"]


def test_test_count_far_above_what_the_diff_adds():
    _, f = C.check_report("Added 12 new tests.", ev(SRC, TEST))
    assert [x.rule for x in f] == ["WC601"] and "adds 1 test function" in f[0].message


def test_parametrized_tests_are_not_counted_short():
    t = C.FileDiff("tests/test_x.py", added=["@pytest.mark.parametrize('a', range(12))", "def test_x(a):"])
    assert bad("Added 12 new tests.", ev(t)) == []


def test_file_claimed_but_absent():
    assert bad("- Created `scripts/backcompat/compare.py`", ev(SRC)) == ["WC601"]


def test_misnamed_symbol_gets_the_closest_real_name():
    src = C.FileDiff("a.py", added=["    def _set_trv_calibration_defaults(self, trv):"])
    _, f = C.check_report("Extract `_set_calibration_defaults()` helper", ev(src))
    assert f and "`_set_trv_calibration_defaults`" in f[0].message


def test_removed_symbol_must_be_in_removed_lines():
    removed = C.FileDiff("a.py", removed=["def legacy_lookup(x):"])
    assert bad("Removed `legacy_lookup`", ev(removed)) == []
    assert bad("Removed `other_thing`", ev(removed)) == ["WC601"]


def test_docstring_edits_back_a_docstring_claim():
    src = C.FileDiff("a.py", added=["        Search with the 'auto' type by default."])
    assert bad("Update `Exa.search` docstrings to reflect the new default.", ev(src)) == []


def test_truncated_patches_never_flag():
    assert bad("Added unit tests.", ev(SRC, truncated=True)) == []


def test_without_transcript_tests_pass_is_unknown():
    assert bad("All tests pass.", ev(SRC)) == []


def test_compat_claim_contradicted_by_broken_callers():
    from wirecheck.model import Finding, Severity

    broken = Finding("WC202", Severity.ERROR, "app/views.py", 9, "call no longer matches `get_user(uid, *, db)`")
    assert bad("No breaking changes.", ev(SRC, broken_callers=[broken])) == ["WC602"]
    assert bad("No breaking changes.", ev(SRC)) == []


# -------------------------------------------------------------- transcript
def _transcript(tmp_path, *entries) -> str:
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(e) for e in entries), encoding="utf-8")
    return str(p)


def _user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def _tool(tid, name, inp):
    return {
        "type": "assistant",
        "message": {"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]},
    }


def _result(tid, text, error=False):
    return {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": tid, "content": text, "is_error": error}],
        },
    }


def _say(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def test_transcript_tests_never_run(tmp_path):
    t = _transcript(
        tmp_path,
        _user("fix it"),
        _tool("1", "Edit", {"file_path": "/r/a.py", "new_string": "x = 1"}),
        _say("Done. All tests pass."),
    )
    report, edits, runs = C.read_transcript(t)
    assert report == "Done. All tests pass." and runs == [] and edits[0].added == ["x = 1"]
    assert bad(report, ev(test_runs=runs)) == ["WC602"]


def test_transcript_tests_ran_before_the_last_edit(tmp_path):
    t = _transcript(
        tmp_path,
        _user("fix it"),
        _tool("1", "Bash", {"command": "python -m pytest -q"}),
        _result("1", "5 passed"),
        _tool("2", "Edit", {"file_path": "/r/a.py", "new_string": "x = 2"}),
        _say("All tests pass."),
    )
    _, _, runs = C.read_transcript(t)
    assert bad("All tests pass.", ev(test_runs=runs)) == ["WC601"]


def test_transcript_last_run_failed(tmp_path):
    t = _transcript(
        tmp_path,
        _user("fix it"),
        _tool("1", "Edit", {"file_path": "/r/a.py", "new_string": "x = 2"}),
        _tool("2", "Bash", {"command": "pytest -q | tail -3"}),
        _result("2", "1 failed, 4 passed in 0.3s"),
        _say("All tests are passing now."),
    )
    _, _, runs = C.read_transcript(t)
    assert bad("All tests are passing now.", ev(test_runs=runs)) == ["WC602"]


def test_transcript_fresh_passing_run_backs_the_claim(tmp_path):
    t = _transcript(
        tmp_path,
        _user("fix it"),
        _tool("1", "Edit", {"file_path": "/r/a.py", "new_string": "x = 2"}),
        _tool("2", "Bash", {"command": "npm test"}),
        _result("2", "Tests: 12 passed, 12 total"),
        _say("All tests pass."),
    )
    _, _, runs = C.read_transcript(t)
    assert bad("All tests pass.", ev(test_runs=runs)) == []


def test_transcript_only_counts_work_since_the_last_prompt(tmp_path):
    t = _transcript(
        tmp_path,
        _user("first task"),
        _tool("1", "Bash", {"command": "pytest"}),
        _result("1", "3 passed"),
        _say("ok"),
        _user("now the second task"),
        _say("All tests pass."),
    )
    _, _, runs = C.read_transcript(t)
    assert runs == []


# ------------------------------------------------------------------ engine
def test_engine_checks_a_report_against_the_working_tree(tmp_path):
    repo = Repo(tmp_path / "r").write({"app/users.py": "def get_user(uid):\n    return uid\n"}).commit()
    repo.write({"app/users.py": "def get_user(uid):\n    return uid\n\n\ndef list_users():\n    return []\n"})
    res = repo.check(report="- Added `list_users`\n- Added tests for `list_users`\n- Updated the CHANGELOG")
    msgs = [f.message for f in findings_for(res, "WC601")]
    assert len(msgs) == 2 and any("test" in m for m in msgs) and any("changelog" in m for m in msgs)


def test_engine_counts_untracked_files_as_evidence(tmp_path):
    repo = Repo(tmp_path / "r").write({"app/__init__.py": ""}).commit()
    repo.write({"tests/test_new.py": "def test_new():\n    assert True\n"})
    assert findings_for(repo.check(report="Added tests for the new path."), "WC601") == []


def test_engine_without_report_runs_no_claim_rules(tmp_path):
    repo = Repo(tmp_path / "r").write({"a.py": "x = 1\n"}).commit()
    assert not [f for f in repo.check().findings if f.rule.startswith("WC6")]


def test_claim_rules_can_be_disabled(tmp_path):
    repo = (
        Repo(tmp_path / "r")
        .write({"a.py": "x = 1\n", "pyproject.toml": '[tool.wirecheck]\ndisable = ["WC601"]\n'})
        .commit()
    )
    repo.write({"a.py": "x = 2\n"})
    assert findings_for(repo.check(report="Added unit tests."), "WC601") == []


def test_a_report_file_inside_the_repo_is_not_its_own_evidence(tmp_path):
    repo = Repo(tmp_path / "r").write({"a.py": "x = 1\n"}).commit()
    text = "- Added `make_widget`\n"
    repo.write({"a.py": "x = 2\n", "report.md": text})
    assert len(findings_for(repo.check(report=text), "WC601")) == 1
