"""Engine behaviour: modes of operation, robustness, cache, result helpers."""

import subprocess

import pytest

from helpers_repo import Repo, findings_for
from wirecheck.engine import FAST_RULES, run_check
from wirecheck.model import Severity

BASE = {
    "app/__init__.py": "",
    "app/core.py": "def real(x):\n    return x\n",
    "app/api.py": "from app.core import real\n\ndef go():\n    return real(1)\n",
}


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "r").write(BASE).commit()


def test_clean_tree_has_no_findings(repo):
    result = repo.check()
    assert result.findings == [] and result.files_checked == [] and not result.failed(Severity.INFO)


def test_working_tree_change_is_found_and_counts(repo):
    repo.write({"app/api.py": "from app.core import fake\n"})
    result = repo.check()
    assert [f.rule for f in result.findings] == ["WC101"]
    assert result.counts() == {"error": 1, "warning": 0, "info": 0}
    assert result.failed(Severity.ERROR) and result.base == "HEAD"


def test_staged_mode_reads_the_index_not_the_worktree(repo):
    repo.write({"app/api.py": "from app.core import fake\n"})
    repo.git("add", "app/api.py")
    repo.write({"app/api.py": "from app.core import real\n"})  # unstaged fix
    assert findings_for(repo.check(staged=True), "WC101")
    assert not findings_for(repo.check(), "WC101")


def test_paths_restricts_the_change_set(repo):
    repo.write({"app/api.py": "from app.core import fake\n", "app/other.py": "from app.core import nope\n"})
    result = repo.check(paths=["app/other.py"])
    assert {f.path for f in result.findings} == {"app/other.py"}


def test_explicit_base_revision(repo):
    repo.write({"app/api.py": "from app.core import fake\n"}).commit("bad")
    repo.write({"app/more.py": "X = 1\n"}).commit("more")
    assert not repo.check().findings
    result = repo.check(base="HEAD~2")
    assert findings_for(result, "WC101")


def test_files_mode_and_directory_without_git(tmp_path):
    root = tmp_path / "plain"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text("from pkg.b import missing\n")
    (root / "pkg" / "b.py").write_text("present = 1\n")
    result = run_check(root, use_cache=False)
    assert findings_for(result, "WC101") and result.base is None
    only = run_check(root, files=["pkg/b.py"], use_cache=False)
    assert not findings_for(only, "WC101")


def test_repository_without_commits_treats_everything_as_new(tmp_path):
    root = tmp_path / "fresh"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "m.py").write_text("import not_a_real_package_xyz\n")
    result = run_check(root, use_cache=False)
    assert findings_for(result, "WC102")


def test_syntax_error_file_does_not_crash(repo):
    repo.write({"app/broken.py": "def oops(:\n", "app/api.py": "from app.core import fake\n"})
    result = repo.check()
    assert findings_for(result, "WC101")  # other files are still judged


def test_rules_filter_and_fast_rules(repo):
    repo.write({"app/api.py": "from app.core import fake\n\ndef orphan_thing():\n    pass\n"})
    fast = repo.check(rules=FAST_RULES)
    assert {f.rule for f in fast.findings} <= FAST_RULES
    assert "WC301" not in {f.rule for f in fast.findings}
    full = repo.check()
    assert "WC301" in {f.rule for f in full.findings}


def test_cache_reuse_gives_identical_results(repo):
    repo.write({"app/api.py": "from app.core import fake\n\nclass K:\n    def a(self):\n        return self.b\n"})
    cold = run_check(repo.root, use_cache=True)
    warm = run_check(repo.root, use_cache=True)
    assert [f.to_dict() for f in cold.findings] == [f.to_dict() for f in warm.findings]
    assert warm.stats["parsed"] == 0 and warm.stats["cache_hits"] > 0
    assert (repo.root / ".wirecheck" / ".gitignore").read_text() == "*\n"


def test_corrupt_cache_is_ignored(repo):
    run_check(repo.root, use_cache=True)
    (repo.root / ".wirecheck" / "cache.json").write_text("{not json")
    assert run_check(repo.root, use_cache=True).findings == []


def test_run_from_subdirectory_uses_repo_root(repo):
    repo.write({"app/api.py": "from app.core import fake\n"})
    result = run_check(repo.root / "app", use_cache=False)
    assert result.root == repo.root.resolve() and findings_for(result, "WC101")


def test_missing_files_are_named(tmp_path):
    from wirecheck.engine import missing_files

    (tmp_path / "a.py").write_text("x = 1\n")
    assert missing_files(tmp_path, ["a.py", str(tmp_path / "a.py"), "no/such.py"]) == ["no/such.py"]
    with pytest.raises(ValueError, match="no/such.py"):
        run_check(tmp_path, files=["no/such.py"], use_cache=False)
