"""Process-provider projection gate + authorization (unify-data-provider-plane 5.1-5.3)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from fd_capability_catalog.resolution import Scope

TOOL = Path(__file__).resolve().parents[1] / "tools" / "process_provider_projection.py"


def _load():
    import sys
    spec = importlib.util.spec_from_file_location("_ppp", TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_ppp"] = mod  # dataclasses resolves string annotations via sys.modules
    spec.loader.exec_module(mod)
    return mod


class FakeGate:
    """Stand-in for check_rest_surface with a controllable gate verdict."""

    INTERNAL_CONTRACT_FILES = []
    STOREFRONT_CONTRACT = (Path("none"), "storefront")
    TRADE_CONTRACT = (Path("none"), "trade")
    INDUSTRY_CONTRACT = (Path("none"), "industry")

    def __init__(self, problems=()):
        self.problems = list(problems)

    def check(self, api_dir, pagesets_dir):
        return self.problems

    def derive_declared(self, pagesets_dir):
        return {("GET", "/erp/x"): ("/erp/x", "supply-chain.se")}, []

    def _derive_declared_from_files(self, files):
        return {}, []

    @staticmethod
    def norm(path):
        import re
        return re.sub(r"\{[^}]+\}", "{}", path.strip())


@pytest.fixture
def api(tmp_path):
    d = tmp_path / "api"
    d.mkdir()
    (d / "faces.py").write_text(
        "class App:\n"
        "    def get(self, path):\n"
        "        return lambda fn: fn\n"
        "app = App()\n"
        "@app.get('/erp/x')\n"
        "def x(ctx=Depends(se_route('crm.read'))):\n"
        "    return None\n")
    return d


def test_drift_blocks_projection(api, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "load_gate", lambda: FakeGate(["drift"]))
    entries, problems = mod.project(api, api)
    assert entries == []
    assert problems == ["drift"]


def test_green_gate_projects_scopes_from_implementation(api, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "load_gate", lambda: FakeGate())
    entries, problems = mod.project(api, api)
    assert problems == []
    assert entries == [{
        "external_key": "erp.get./erp/x",
        "kind": "capability",
        "name": "GET /erp/x",
        "method": "GET",
        "path": "/erp/x",
        "required_scopes": ["crm.read"],
        "declared_in": "supply-chain.se",
        "served_by": "fd-erp-vertical-api",
    }]


def test_missing_scope_denies_and_does_not_invoke(api, monkeypatch):
    mod = _load()
    entry = {"external_key": "erp.get./erp/x", "required_scopes": ["crm.read"]}
    calls = []
    agent = Scope.of(["erp.get./erp/x", "crm.read"])
    owner = Scope.of(["erp.get./erp/x", "crm.read"])
    pack = Scope.of(["erp.get./erp/x"])  # narrowest layer lacks crm.read
    with pytest.raises(mod.PermissionDenied) as exc:
        mod.invoke(entry, lambda: calls.append("ran"), agent_scope=agent,
                   owner_scope=owner, pack_scope=pack)
    assert "crm.read" in str(exc.value)
    assert calls == []


def test_all_three_layers_allow_executes(api, monkeypatch):
    mod = _load()
    entry = {"external_key": "erp.get./erp/x", "required_scopes": ["crm.read"]}
    every = Scope.of(["erp.get./erp/x", "crm.read"])
    out = mod.invoke(entry, lambda: "done", agent_scope=every,
                     owner_scope=every, pack_scope=every)
    assert out == "done"


def test_capability_itself_must_be_in_the_intersection():
    mod = _load()
    entry = {"external_key": "erp.get./erp/x", "required_scopes": []}
    agent = Scope.of(["erp.get./erp/x"])
    owner = Scope.of(["other.capability"])
    pack = Scope.of(["erp.get./erp/x"])
    auth = mod.authorize(entry, agent_scope=agent, owner_scope=owner, pack_scope=pack)
    assert not auth.allowed


def test_projection_writes_capability_nodes_into_catalog(api, monkeypatch, tmp_path):
    from fd_capability_catalog.adapter import build_kernel

    mod = _load()
    monkeypatch.setattr(mod, "load_gate", lambda: FakeGate())
    entries, problems = mod.project(api, api)
    assert problems == []
    db = str(tmp_path / "catalog.db")
    out = mod.write_to_catalog(entries, db, "org:finddata")
    assert out["by_kind"] == {"capability": 1}
    units = build_kernel(db).live_units(scope_id="org:finddata")
    assert units[0].kind == "capability"
    assert units[0].attrs["required_scopes"] == ["crm.read"]
