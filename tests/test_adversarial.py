"""Adversarial probes: each test pins one defect found by the tester.

Every test fails today and is marked `xfail(strict=True)`; the fixer removes the marker when fixing.
"""

import pytest

from helpers_repo import Repo, findings_for
from wirecheck import cli

PYPROJECT = """
    [project]
    name = "app"
    dependencies = ["pytest"]
"""


def _repo(tmp_path, files):
    return Repo(tmp_path).write({"pyproject.toml": PYPROJECT, **files}).commit()


# ---------------------------------------------------------------- recall: renamed modules
@pytest.mark.xfail(
    strict=True,
    reason="DEFECT-1: WC203 silent when a module is renamed with git (pure rename) and importers still use the old name",
)
def test_git_renamed_module_breaks_importers(tmp_path):
    repo = _repo(
        tmp_path,
        {
            "app/__init__.py": "from app import a, b\n",
            "app/a.py": "def f(x):\n    return x\n",
            "app/b.py": "from app.a import f\nprint(f(1))\n",
        },
    )
    repo.git("mv", "app/a.py", "app/alpha.py")
    hits = [f for f in findings_for(repo.check(), "WC203") if f.path == "app/b.py"]
    assert hits, "importer of the renamed module must be reported"
    assert "app.alpha" in hits[0].message + hits[0].hint, "hint should name the module's new location"


# ---------------------------------------------------------------- precision: duck-typing guards
MAILER = {
    "app/__init__.py": "from app import svc\n",
    "app/dep.py": "class Mailer:\n    def send(self, to, body):\n        return True\n",
    "app/svc.py": "x = 1\n",
}


@pytest.mark.xfail(strict=True, reason="DEFECT-2: WC105 error on attribute access guarded by hasattr()")
def test_hasattr_guard_is_not_unknown_member(tmp_path):
    repo = _repo(tmp_path, MAILER)
    repo.write(
        {
            "app/svc.py": """
                from app.dep import Mailer


                class Svc:
                    def __init__(self, dep: Mailer):
                        self.dep = dep

                    def a(self):
                        if hasattr(self.dep, "flush"):
                            self.dep.flush()
                        return self.dep.send("x", "y")


                print(Svc(Mailer()).a())
            """
        }
    )
    assert findings_for(repo.check(), "WC105") == []


@pytest.mark.xfail(strict=True, reason="DEFECT-3: WC105 error on attribute access inside try/except AttributeError")
def test_try_except_attributeerror_is_not_unknown_member(tmp_path):
    repo = _repo(tmp_path, MAILER)
    repo.write(
        {
            "app/svc.py": """
                from app.dep import Mailer


                def go(m: Mailer):
                    try:
                        return m.flush()
                    except AttributeError:
                        return None


                print(go(Mailer()))
            """
        }
    )
    assert findings_for(repo.check(), "WC105") == []


# ---------------------------------------------------------------- precision: enum mix-ins
@pytest.mark.xfail(
    strict=True,
    reason="DEFECT-4: WC105 error for int/str methods on IntEnum/IntFlag/StrEnum members (treated as plain Enum)",
)
def test_int_and_str_enum_members_have_builtin_methods(tmp_path):
    repo = _repo(
        tmp_path,
        {
            "app/__init__.py": "from app import u\n",
            "app/e.py": """
                import enum


                class Level(enum.IntEnum):
                    LOW = 1


                class Perm(enum.IntFlag):
                    R = 4


                class Mode(enum.StrEnum):
                    FAST = "fast"
            """,
            "app/u.py": "x = 1\n",
        },
    )
    repo.write(
        {
            "app/u.py": """
                from app.e import Level, Mode, Perm


                def g(level: Level, perm: Perm, mode: Mode):
                    return level.bit_length(), perm.bit_length(), mode.upper()


                print(g(Level.LOW, Perm.R, Mode.FAST))
            """
        }
    )
    assert findings_for(repo.check(), "WC105") == []


# ---------------------------------------------------------------- precision: monorepo
@pytest.mark.xfail(
    strict=True,
    reason="DEFECT-5: monorepo packages/*/src roots and per-package pyproject not detected; sibling package -> WC102 error",
)
def test_monorepo_sibling_package_is_first_party(tmp_path):
    repo = (
        Repo(tmp_path)
        .write(
            {
                "packages/alpha/pyproject.toml": '[project]\nname = "alpha"\n',
                "packages/alpha/src/alpha/__init__.py": "",
                "packages/alpha/src/alpha/util.py": "def helper():\n    return 1\n",
                "packages/beta/pyproject.toml": '[project]\nname = "beta"\ndependencies = ["alpha"]\n',
                "packages/beta/src/beta/__init__.py": "from beta import main\n",
                "packages/beta/src/beta/main.py": "def run():\n    return 0\n",
            }
        )
        .commit()
    )
    repo.write(
        {"packages/beta/src/beta/main.py": "from alpha.util import helper\n\n\ndef run():\n    return helper()\n"}
    )
    rules = repo.rules()
    assert "WC102" not in rules and "WC101" not in rules


# ---------------------------------------------------------------- recall: honesty
TESTED = {
    "app/__init__.py": "from app import m\n",
    "app/m.py": "def f(x):\n    return x * 2\n",
    "tests/test_m.py": """
        from app.m import f


        def test_f():
            assert f(2) == 4
            assert f(0) == 0
    """,
}


@pytest.mark.xfail(strict=True, reason="DEFECT-6: WC403 misses a module-level `pytestmark = pytest.mark.skip`")
def test_module_level_pytestmark_skip_is_weakening(tmp_path):
    repo = _repo(tmp_path, TESTED)
    repo.write(
        {
            "tests/test_m.py": """
                import pytest

                from app.m import f

                pytestmark = pytest.mark.skip(reason="flaky")


                def test_f():
                    assert f(2) == 4
                    assert f(0) == 0
            """
        }
    )
    assert findings_for(repo.check(), "WC403")


@pytest.mark.xfail(
    strict=True, reason="DEFECT-7: gutting an existing implementation to `raise NotImplementedError` is not reported"
)
def test_gutted_existing_function_is_placeholder(tmp_path):
    repo = _repo(
        tmp_path,
        {
            "app/__init__.py": "from app import a\n",
            "app/a.py": "def total(xs):\n    s = sum(xs)\n    return s + 1\n\n\nprint(total([1]))\n",
        },
    )
    repo.write({"app/a.py": "def total(xs):\n    raise NotImplementedError\n\n\nprint(total([1]))\n"})
    assert findings_for(repo.check(), "WC401")


# ---------------------------------------------------------------- recall: non-importable file names
@pytest.mark.xfail(
    strict=True, reason="DEFECT-8: changed scripts with non-identifier names (scripts/build-docs.py) are never checked"
)
def test_hyphenated_script_is_checked(tmp_path):
    repo = _repo(tmp_path, {"app/__init__.py": "from app import a\n", "app/a.py": "def f():\n    return 1\n"})
    repo.write({"scripts/build-docs.py": "from app.a import fetch_all\n\nprint(fetch_all())\n"})
    hits = [f for f in findings_for(repo.check(), "WC101") if f.path == "scripts/build-docs.py"]
    assert hits


# ---------------------------------------------------------------- recall: unparsable file
@pytest.mark.xfail(
    strict=True, reason="DEFECT-9: a changed file with a syntax error produces no finding; the gate passes"
)
def test_syntax_error_in_changed_file_is_reported(tmp_path):
    repo = _repo(tmp_path, {"app/__init__.py": "from app import u\n", "app/u.py": "x = 1\n"})
    repo.write({"app/u.py": "def f(:\n    pass\n"})
    assert [f for f in repo.check().findings if f.path == "app/u.py"]


# ---------------------------------------------------------------- recall: receiver types
@pytest.mark.xfail(
    strict=True, reason="DEFECT-10: class-level annotation `dep: Mailer` not used as the type of self.dep"
)
def test_class_level_annotation_types_self_attribute(tmp_path):
    repo = _repo(tmp_path, MAILER)
    repo.write(
        {
            "app/svc.py": """
                from app.dep import Mailer


                class Svc:
                    dep: Mailer

                    def __init__(self, dep):
                        self.dep = dep

                    def a(self):
                        return self.dep.send_email("x", "y")


                print(Svc(Mailer()).a())
            """
        }
    )
    (f,) = findings_for(repo.check(), "WC105")
    assert "send" in f.hint


@pytest.mark.xfail(
    strict=True, reason="DEFECT-11: `self.dep = dep or Mailer()` loses the receiver type; hallucinated member missed"
)
def test_dep_or_default_keeps_receiver_type(tmp_path):
    repo = _repo(tmp_path, MAILER)
    repo.write(
        {
            "app/svc.py": """
                from app.dep import Mailer


                class Svc:
                    def __init__(self, dep: Mailer | None = None):
                        self.dep = dep or Mailer()

                    def a(self):
                        return self.dep.send_email("x", "y")


                print(Svc(Mailer()).a())
            """
        }
    )
    assert findings_for(repo.check(), "WC105")


# ---------------------------------------------------------------- hint quality
@pytest.mark.xfail(
    strict=True, reason="DEFECT-12: WC402 message 'quotes' a label ('implement later') not present in the code"
)
def test_give_up_message_quotes_the_source(tmp_path):
    repo = _repo(tmp_path, {"app/__init__.py": "from app import k\n", "app/k.py": "x = 1\n"})
    repo.write({"app/k.py": 'def impl(path):\n    """Implement me."""\n    return path\n\n\nprint(impl(1))\n'})
    (f,) = findings_for(repo.check(), "WC402")
    assert "implement me" in f.message.lower()


# ---------------------------------------------------------------- CLI robustness
@pytest.mark.xfail(
    strict=True, reason="DEFECT-13: `map --budget -5` exits 0 with empty output instead of a usage error"
)
def test_map_negative_budget_is_usage_error(tmp_path, capsys):
    _repo(tmp_path, {"app/__init__.py": "", "app/a.py": "def f():\n    return 1\n"})
    with pytest.raises(SystemExit) as exc:
        cli.main(["map", "--root", str(tmp_path), "--budget", "-5"])
    assert exc.value.code == 2


@pytest.mark.xfail(
    strict=True,
    reason="DEFECT-14: `check --files` with a missing file reports '1 file checked, no findings' and exits 0",
)
def test_check_files_missing_path_is_error(tmp_path, capsys):
    _repo(tmp_path, {"app/__init__.py": "", "app/a.py": "def f():\n    return 1\n"})
    try:
        code = cli.main(["check", "--root", str(tmp_path), "--files", "no/such.py"])
    except SystemExit as exc:  # argparse-style rejection is fine too
        code = exc.code
    assert code == 2
