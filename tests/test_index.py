"""Part B: project index, class table, name and callee resolution, cache."""

from textwrap import dedent

import pytest

from wirecheck import index as index_mod
from wirecheck.config import Config
from wirecheck.index import build_index, module_name_for


def make(tmp_path, files: dict[str, str], use_cache: bool = False):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(dedent(text).lstrip("\n"))
    return build_index(tmp_path, Config(root=tmp_path), use_cache=use_cache)


FILES = {
    "src/shop/__init__.py": "from shop.models import Order\n",
    "src/shop/models.py": """
        import enum
        import json
        from dataclasses import dataclass


        class Base:
            def save(self):
                return 1


        class Order(Base):
            def __init__(self, oid, *, note=None):
                self.oid = oid

            def total(self):
                return 0


        class Status(enum.Enum):
            OPEN = 1


        @dataclass
        class Line:
            sku: str
            qty: int = 1


        class Encoder(json.JSONEncoder):
            pass


        class Empty:
            pass


        def helper(x):
            return x
    """,
    "src/shop/views.py": """
        from shop import Order
        from shop.models import helper as h
        import shop.models as m
    """,
}


@pytest.fixture
def idx(tmp_path):
    return make(tmp_path, FILES)


def test_module_names_and_source_roots(idx):
    assert idx.source_roots[0] == "src"
    assert {"shop", "shop.models", "shop.views"} <= set(idx.modules)
    assert module_name_for("src/shop/a-b.py", ["src", "."]) == ""  # not importable


def test_resolution_through_reexports_and_aliases(idx):
    views = idx.modules["shop.views"]
    assert idx.resolve_dotted(views, "Order").fq == "shop.models.Order"
    assert idx.resolve_dotted(views, "h").kind == "function"
    assert idx.resolve_dotted(views, "m.helper").fq == "shop.models.helper"
    assert idx.resolve_dotted(views, "m.Order.total").kind == "method"
    assert idx.resolve_dotted(views, "nothing") is None
    assert idx.resolve_dotted(views, "m.json") is None  # external


def test_member_lookup_is_three_valued(idx):
    assert idx.class_has_member("shop.models.Order", "save") is True  # inherited
    assert idx.class_has_member("shop.models.Order", "oid") is True
    assert idx.class_has_member("shop.models.Order", "missing") is False
    assert idx.class_has_member("shop.models.Encoder", "missing") is None  # external base
    assert idx.class_has_member("shop.models.Status", "value") is True
    assert idx.class_has_member("shop.models.Status", "missing") is False
    assert idx.lookup_member_owner("shop.models.Order", "save") == "shop.models.Base"


def test_constructor_specs(idx):
    spec, mode = idx.constructor_spec("shop.models.Order")
    assert mode == "init" and spec.positional == ["self", "oid"] and spec.kwonly == ["note"]
    spec, mode = idx.constructor_spec("shop.models.Line")
    assert mode == "fields" and spec.positional == ["sku", "qty"]
    assert idx.constructor_spec("shop.models.Empty")[1] == "none"
    assert idx.constructor_spec("shop.models.Encoder") is None
    assert idx.constructor_spec("shop.models.Status") is None


def test_subclasses_and_resolve_type(idx):
    assert "shop.models.Order" in idx.descendants("shop.models.Base")
    models = idx.modules["shop.models"]
    assert idx.resolve_type(models, "@class:Order") == "shop.models.Order"
    assert idx.resolve_type(idx.modules["shop.views"], "m.Line") == "shop.models.Line"
    assert idx.resolve_type(models, "json.JSONEncoder") is None


def test_cache_round_trip_preserves_every_fact(tmp_path):
    first = make(tmp_path, FILES, use_cache=True)
    first.save_cache()
    second = build_index(tmp_path, Config(root=tmp_path), use_cache=True)
    assert second.stats["parsed"] == 0
    for name, mod in first.modules.items():
        assert second.modules[name] == mod


def test_parallel_parse_matches_serial(tmp_path, monkeypatch):
    files = {f"pkg/m{i}.py": f"class C{i}:\n    def f(self, a, b=1):\n        return self.g(a)\n" for i in range(12)}
    files["pkg/__init__.py"] = ""
    serial = make(tmp_path, files)
    monkeypatch.setattr(index_mod, "_PARALLEL_THRESHOLD", 2)
    parallel = build_index(tmp_path, Config(root=tmp_path), use_cache=False)
    assert serial.modules == parallel.modules


def test_overrides_replace_and_drop_files(tmp_path):
    idx = make(tmp_path, {"a.py": "X = 1\n", "b.py": "Y = 2\n"})
    assert "a" in idx.modules
    other = build_index(tmp_path, Config(root=tmp_path), overrides={"a.py": "Z = 3\n", "b.py": None}, use_cache=False)
    assert "Z" in other.modules["a"].symbols and "b" not in other.modules
