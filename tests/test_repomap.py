import types
from pathlib import Path

import pytest

from wirecheck import repomap


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


@pytest.fixture
def project(tmp_path):
    write(tmp_path, "app/__init__.py", "")
    write(
        tmp_path,
        "app/billing.py",
        "from .models import Invoice\n\n\ndef charge_invoice(invoice: Invoice, amount: int) -> bool:\n"
        "    return True\n\n\nclass PaymentGateway:\n    def __init__(self, key):\n        self.key = key\n\n"
        "    def refund(self, invoice_id, *, reason=None):\n        return None\n\n    def _secret(self):\n"
        "        return 1\n",
    )
    write(tmp_path, "app/models.py", "class Invoice:\n    total: int = 0\n\n\nclass User:\n    pass\n")
    write(
        tmp_path,
        "app/users.py",
        "from .models import User\n\n\ndef create_user(email, name=None):\n    return User()\n",
    )
    write(tmp_path, "app/handlers/__init__.py", "from . import alpha, beta, gamma, zeta\n")
    for name in ("alpha", "beta", "gamma", "zeta"):
        write(tmp_path, f"app/handlers/{name}.py", f"def handle_{name}(event):\n    return event\n")
    write(tmp_path, "app/handlers/delta.py", "def handle_delta(event):\n    return event\n")
    write(
        tmp_path,
        "tests/test_users.py",
        "from app.users import create_user\n\ndef test_x():\n    assert create_user('a')\n",
    )
    return tmp_path


def index_of(root):
    index, _conv, _cfg = repomap.load_contracts(root)
    return index


def test_split_and_task_words():
    assert repomap.split_identifier("HTTPClient.send_request") == ["http", "client", "send", "request"]
    words, idents = repomap.task_words("Add a refund flow to PaymentGateway and the invoices")
    assert {"refund", "payment", "gateway", "invoice"} <= words
    assert "add" not in words and "the" not in words
    assert "PaymentGateway" in idents


def test_pagerank_basic_properties():
    graph = {"a": {"b": 1.0}, "b": {"c": 1.0}, "c": {}, "d": {"c": 1.0}}
    r1 = repomap.pagerank(graph)
    assert abs(sum(r1.values()) - 1.0) < 1e-6
    assert r1["c"] == max(r1.values())
    assert repomap.pagerank(graph) == r1  # deterministic
    seeded = repomap.pagerank(graph, {"d": 1.0}, reverse_weight=0.0)
    assert seeded["d"] > r1["d"] and seeded["a"] < r1["a"]
    assert repomap.pagerank({}) == {}


def test_module_graph_edges(project):
    graph = repomap.module_graph(index_of(project))
    assert "app.models" in graph["app.billing"]
    assert "app.handlers.alpha" in graph["app.handlers"]
    assert "tests.test_users" not in graph  # tests are not part of the map


def test_rank_prefers_task_and_changed(project):
    index = index_of(project)
    ranked = [n for n, _ in repomap.rank_modules(index, "add a refund reason to the payment gateway")]
    assert ranked[0] == "app.billing"
    ranked2 = [n for n, _ in repomap.rank_modules(index, "", changed=["app/users.py"])]
    assert ranked2[0] == "app.users"


def test_outline_lines(project):
    index = index_of(project)
    lines = repomap.outline_module(index.by_path["app/billing.py"])
    assert lines[0] == "app/billing.py:"
    assert "  def charge_invoice(invoice: Invoice, amount: int) -> bool" in lines
    assert "  class PaymentGateway:" in lines
    assert "    def refund(self, invoice_id, *, reason=None)" in lines
    assert "    def __init__(self, key)" in lines
    assert not any("_secret" in line for line in lines)


def test_render_map_respects_budget(project):
    index = index_of(project)
    small = repomap.render_map(index, "refund", budget_tokens=30)
    assert len(small) <= 30 * repomap.CHARS_PER_TOKEN
    assert small.startswith("app/billing.py:")
    big = repomap.render_map(index, "refund", budget_tokens=5000)
    assert "app/users.py:" in big and "app/models.py:" in big
    assert repomap.render_map(index, "refund", budget_tokens=5000) == big


def test_build_context_card(project):
    card = repomap.build_context(project, "add a new event handler epsilon", budget_tokens=1500)
    assert card.startswith("# wirecheck contract card: add a new event handler epsilon")
    assert "must be registered in `app/handlers/__init__.py`" in card
    assert "## Repository map" in card
    assert "def handle_alpha(event)" in card
    assert len(card) <= 1500 * repomap.CHARS_PER_TOKEN + 400
    assert repomap.build_context(project, "add a new event handler epsilon", budget_tokens=1500) == card


def test_build_context_includes_co_change(project, monkeypatch):
    rule = types.SimpleNamespace(antecedent="app/models.py", consequent="app/billing.py", support=9, confidence=0.9)
    fake = types.SimpleNamespace(
        mine_history=lambda root, **kw: types.SimpleNamespace(
            partners=lambda p, **kw: [rule] if p == "app/models.py" else []
        )
    )
    import wirecheck

    monkeypatch.setattr(wirecheck, "history", fake, raising=False)
    monkeypatch.setitem(__import__("sys").modules, "wirecheck.history", fake)
    card = repomap.build_context(project, "change invoice model", changed=["app/models.py"])
    assert "When you change `app/models.py`, also update `app/billing.py` (90% of 9" in card


def test_build_context_survives_broken_history(project, monkeypatch):
    def boom(root, **kw):
        raise RuntimeError("no git")

    import sys

    import wirecheck

    fake = types.SimpleNamespace(mine_history=boom)
    monkeypatch.setattr(wirecheck, "history", fake, raising=False)
    monkeypatch.setitem(sys.modules, "wirecheck.history", fake)
    assert "## Repository map" in repomap.build_context(project, "users")
