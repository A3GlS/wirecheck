"""Regression tests for false alarms found by running wirecheck on real agent PRs and human commits.

Each test reproduces, in miniature, a pattern from a real repository where an earlier
version of wirecheck raised an error on correct code.
"""

from helpers_repo import Repo, findings_for


def errors(result):
    return [f for f in result.findings if f.severity.value == "error"]


def test_namespace_package_under_src_with_bare_subpackage_import(tmp_path):
    # poetry: src/poetry has no __init__.py (shared namespace), and some file imports `utils`.
    repo = (
        Repo(tmp_path)
        .write(
            {
                "src/poetry/utils/__init__.py": "",
                "src/poetry/utils/download.py": "def download_file(url):\n    return url\n",
                "src/poetry/console.py": "from poetry.utils.download import download_file\n",
                "docs/conf.py": "import utils\n",
            }
        )
        .commit()
    )
    repo.write({"src/poetry/installer.py": "from poetry.utils.download import download_file\n\nX = download_file\n"})
    assert not errors(repo.check())


def test_imports_through_the_src_directory_resolve(tmp_path):
    repo = (
        Repo(tmp_path)
        .write(
            {"src/__init__.py": "", "src/tools/__init__.py": "", "src/tools/search.py": "def find(q):\n    return q\n"}
        )
        .commit()
    )
    repo.write({"src/agent.py": "from src.tools.search import find\n\n\ndef run():\n    return find('x')\n"})
    result = repo.check()
    assert not findings_for(result, "WC102") and not findings_for(result, "WC101")
    repo.write({"src/agent.py": "from src.tools.search import lookup\n"})
    (f,) = findings_for(repo.check(), "WC101")  # a hallucinated name through src. is still caught
    assert "lookup" in f.message


def test_bare_import_of_a_helper_in_an_ancestor_directory(tmp_path):
    repo = (
        Repo(tmp_path)
        .write(
            {
                "tests/test_helpers.py": "def make():\n    return 1\n",
                "tests/model/test_a.py": "def test_a():\n    assert 1 == 1\n",
            }
        )
        .commit()
    )
    repo.write({"tests/model/test_b.py": "from test_helpers import make\n\n\ndef test_b():\n    assert make() == 1\n"})
    assert not findings_for(repo.check(), "WC102")


def test_module_dunder_attributes_exist(tmp_path):
    repo = Repo(tmp_path).write({"app/__init__.py": "", "app/state.py": "X = 1\n"}).commit()
    repo.write({"app/paths.py": "from app import state\n\nHERE = state.__file__\nNAME = state.__name__\n"})
    assert not findings_for(repo.check(), "WC103")


def test_package_named_like_a_declared_library_is_ambiguous(tmp_path):
    # Home Assistant: custom_components/frigidaire wraps the `frigidaire` library from PyPI.
    repo = (
        Repo(tmp_path)
        .write(
            {
                "requirements.txt": "frigidaire==0.18\n",
                "custom_components/frigidaire/__init__.py": "DOMAIN = 'frigidaire'\n",
                "custom_components/frigidaire/sensor.py": "import frigidaire\n",
                "main.py": "import frigidaire\n",
            }
        )
        .commit()
    )
    repo.write({"custom_components/frigidaire/climate.py": "import frigidaire\n\nMODE = frigidaire.Mode\n"})
    result = repo.check()
    assert not findings_for(result, "WC103") and not findings_for(result, "WC101")


def test_gitignored_generated_module_is_not_reported(tmp_path):
    repo = (
        Repo(tmp_path)
        .write({".gitignore": "app/generated/\n", "app/__init__.py": "", "app/core.py": "X = 1\n"})
        .commit()
    )
    repo.write({"app/api.py": "from app.generated.schema_classes import UserClass\n\nU = UserClass\n"})
    assert not findings_for(repo.check(), "WC101")


def test_lazy_import_of_an_unknown_package_is_a_warning(tmp_path):
    repo = (
        Repo(tmp_path)
        .write({"requirements.txt": "requests\n", "app/__init__.py": "", "app/core.py": "X = 1\n"})
        .commit()
    )
    repo.write({"app/plot.py": "def draw():\n    import nonexistent_plotlib_xyz\n    return nonexistent_plotlib_xyz\n"})
    (f,) = findings_for(repo.check(), "WC102")
    assert f.severity.value == "warning"
    repo.write({"app/plot.py": "import nonexistent_plotlib_xyz\n\nP = nonexistent_plotlib_xyz\n"})
    (f,) = findings_for(repo.check(), "WC102")
    assert f.severity.value == "error"  # a top-level import of a package that does not exist


def test_conditional_skip_and_deleted_test_are_warnings(tmp_path):
    base = "import sys\nimport pytest\n\n\ndef test_a():\n    assert 1 + 1 == 2\n\n\ndef test_b():\n    assert 2 * 2 == 4\n"
    repo = Repo(tmp_path).write({"app/__init__.py": "", "tests/test_x.py": base}).commit()
    repo.write(
        {
            "tests/test_x.py": "import sys\nimport pytest\n\n\n"
            "@pytest.mark.skipif(sys.platform == 'win32', reason='posix only')\n"
            "def test_a():\n    assert 1 + 1 == 2\n"
        }
    )
    found = findings_for(repo.check(), "WC403")
    assert found and all(f.severity.value == "warning" for f in found)


def test_unconditional_skip_is_still_an_error(tmp_path):
    base = "def test_a():\n    assert 1 + 1 == 2\n"
    repo = Repo(tmp_path).write({"app/__init__.py": "", "tests/test_x.py": base}).commit()
    repo.write(
        {
            "tests/test_x.py": "import pytest\n\n\n@pytest.mark.skip(reason='later')\ndef test_a():\n    assert 1 + 1 == 2\n"
        }
    )
    (f,) = findings_for(repo.check(), "WC403")
    assert f.severity.value == "error"


def test_home_assistant_manifest_requirements_count_as_declared(tmp_path):
    repo = (
        Repo(tmp_path)
        .write(
            {
                "custom_components/frigidaire/manifest.json": '{"domain": "frigidaire", "requirements": ["frigidaire==0.18.2"]}',
                "custom_components/frigidaire/__init__.py": "DOMAIN = 'frigidaire'\n",
                "custom_components/frigidaire/sensor.py": "import frigidaire\n",
            }
        )
        .commit()
    )
    repo.write({"custom_components/frigidaire/climate.py": "import frigidaire\n\nMODE = frigidaire.Mode\n"})
    result = repo.check()
    assert not findings_for(result, "WC103") and not findings_for(result, "WC101")


def test_notebook_imports_count_as_wiring(tmp_path):
    repo = (
        Repo(tmp_path)
        .write(
            {
                "lib/__init__.py": "",
                "lib/a.py": "def fa():\n    return 1\n",
                "lib/b.py": "def fb():\n    return 2\n",
                "use_a.py": "from lib.a import fa\n",
                "use_b.py": "from lib.b import fb\n",
            }
        )
        .commit()
    )
    repo.write(
        {
            "lib/agg.py": "def aggregate(rows):\n    return list(rows)\n",
            "examples/demo.ipynb": '{"cells": [{"source": ["from lib.agg import aggregate\\n"]}]}',
        }
    )
    assert not findings_for(repo.check(), "WC302")


def test_declared_namespace_distribution_inside_own_namespace(tmp_path):
    # poetry: the `poetry` project imports `poetry.core.*`, which the declared `poetry-core` provides.
    repo = (
        Repo(tmp_path)
        .write(
            {
                "pyproject.toml": '[tool.poetry]\nname = "poetry"\n\n[tool.poetry.dependencies]\npoetry-core = "^1.0"\n',
                "src/poetry/utils/__init__.py": "",
                "src/poetry/utils/helpers.py": "def f():\n    return 1\n",
            }
        )
        .commit()
    )
    repo.write({"src/poetry/provider.py": "from poetry.core.version.markers import parse_marker\n\nX = parse_marker\n"})
    assert not findings_for(repo.check(), "WC101")


def test_missing_own_submodule_is_still_reported_beside_a_namespace_dependency(tmp_path):
    repo = (
        Repo(tmp_path)
        .write(
            {
                "pyproject.toml": '[tool.poetry]\nname = "poetry"\n\n[tool.poetry.dependencies]\npoetry-core = "^1.0"\n',
                "src/poetry/utils/__init__.py": "",
                "src/poetry/utils/helpers.py": "def f():\n    return 1\n",
            }
        )
        .commit()
    )
    repo.write({"src/poetry/provider.py": "from poetry.utils.missing import g\n\nX = g\n"})
    assert findings_for(repo.check(), "WC101")


def test_invalid_pyproject_is_ignored_not_fatal(tmp_path, capsys):
    # gnome-keysign: a pyproject.toml that defines the same key twice.
    repo = (
        Repo(tmp_path)
        .write({"pyproject.toml": "[tool.x]\na = 1\na = 2\n", "pkg/__init__.py": "", "pkg/a.py": "X = 1\n"})
        .commit()
    )
    repo.write({"pkg/b.py": "from pkg.a import X\n\nY = X\n"})
    result = repo.check()
    assert not errors(result)
    assert "ignoring pyproject.toml" in capsys.readouterr().err


def test_warnings_from_analysed_code_are_not_printed(tmp_path, capsys):
    repo = Repo(tmp_path).write({"pkg/__init__.py": "", "pkg/a.py": "import re\nR = re.compile('\\d+')\n"}).commit()
    repo.write({"pkg/b.py": "from pkg.a import R\n\nS = R\n"})
    repo.check()
    assert "SyntaxWarning" not in capsys.readouterr().err


def test_long_tokens_in_config_files_are_read_in_linear_time(tmp_path):
    # Azure SDKs: recorded test fixtures hold megabytes of base64 in JSON files.
    import time

    blob = '{"body": "' + "A" * 400_000 + '", "handler": "pkg.a:X"}'
    repo = Repo(tmp_path).write({"pkg/__init__.py": "", "pkg/a.py": "X = 1\n", "rec/fixture.json": blob}).commit()
    repo.write({"pkg/b.py": "Y = 2\n"})
    start = time.perf_counter()
    repo.check()
    assert time.perf_counter() - start < 10


def test_monorepo_packages_with_the_same_import_name(tmp_path):
    # airbyte: every connector has its own `unit_tests` package; legoESM splits `legoesm` across packages/*.
    repo = (
        Repo(tmp_path)
        .write(
            {
                "connectors/dest-a/unit_tests/__init__.py": "",
                "connectors/dest-a/unit_tests/conftest.py": "def other():\n    return 1\n",
                "connectors/source-b/unit_tests/__init__.py": "",
                "connectors/source-b/unit_tests/conftest.py": "def get_source():\n    return 2\n",
                "packages/core/legoesm/constants.py": "G = 9.8\n",
                "packages/atmosphere/legoesm/atmosphere/solar.py": "def flux():\n    return 1\n",
            }
        )
        .commit()
    )
    repo.write(
        {
            "connectors/source-b/unit_tests/test_x.py": "from unit_tests.conftest import get_source\n\nX = get_source\n",
            "tests/test_solar.py": "from legoesm import constants\nfrom legoesm.atmosphere.solar import flux\n\nY = (constants, flux)\n",
        }
    )
    assert not findings_for(repo.check(), "WC101")


def test_package_already_imported_elsewhere_is_not_new(tmp_path):
    # openwisp: `rest_framework` is used across the project, declared through an extra we cannot read.
    repo = (
        Repo(tmp_path)
        .write({"app/__init__.py": "", "app/api.py": "import notdeclaredpkg\n\nA = notdeclaredpkg\n"})
        .commit()
    )
    repo.write({"app/views.py": "import notdeclaredpkg\n\nB = notdeclaredpkg\n"})
    assert not findings_for(repo.check(), "WC102")
    repo.write({"app/views.py": "import brandnewpkg\n\nB = brandnewpkg\n"})
    assert findings_for(repo.check(), "WC102")


def test_gettext_underscore_and_cli_test_subcommand_are_not_flagged(tmp_path):
    repo = Repo(tmp_path).write({"app/__init__.py": "", "app/a.py": "X = 1\n"}).commit()
    repo.write(
        {
            "app/server.py": "import logging\n\n\ndef run():\n    logging.info(_('hello'))\n",
            "app/main.py": "import sys\n\nif __name__ == '__main__':\n    if sys.argv[1] == 'test':\n        print('t')\n",
        }
    )
    result = repo.check()
    assert not findings_for(result, "WC104") and not findings_for(result, "WC404")


def test_noqa_f821_silences_undefined_name(tmp_path):
    # pydantic: `frozendict` is a Python 3.15 builtin, marked with a pyflakes F821 noqa comment and skipped on older versions.
    repo = Repo(tmp_path).write({"app/__init__.py": "", "app/a.py": "X = 1\n"}).commit()
    repo.write({"app/b.py": "def f():\n    return frozendictx()  # " + "noqa: F821\n"})
    assert not findings_for(repo.check(), "WC104")
    repo.write({"app/b.py": "def f():\n    return frozendictx()  # " + "noqa: E501\n"})
    assert findings_for(repo.check(), "WC104")


def test_calls_expected_to_raise_type_error_are_not_bad_calls(tmp_path):
    # django: `with self.assertRaisesMessage(TypeError, ...): ignore_warnings(append=...)` is on purpose.
    repo = (
        Repo(tmp_path)
        .write({"app/__init__.py": "", "app/util.py": "def ignore(*, category=None):\n    return category\n"})
        .commit()
    )
    repo.write(
        {
            "tests/test_util.py": (
                "import pytest\n\nfrom app.util import ignore\n\n\n"
                "def test_rejects_append(self=None):\n"
                "    with pytest.raises(TypeError):\n"
                "        ignore(append=True)\n\n\n"
                "class T:\n"
                "    def test_message(self):\n"
                "        with self.assertRaisesMessage(TypeError, 'append'):\n"
                "            ignore(append=True)\n"
            )
        }
    )
    assert not findings_for(repo.check(), "WC201")
    repo.write({"tests/test_util.py": "from app.util import ignore\n\n\ndef test_x():\n    ignore(append=True)\n"})
    assert findings_for(repo.check(), "WC201")
