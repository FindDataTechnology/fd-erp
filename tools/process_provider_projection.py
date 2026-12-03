#!/usr/bin/env python3
"""Project the ERP REST face into process-provider capability nodes.

Change: ``unify-data-provider-plane`` task 5.1-5.3. The projection's input is the
system's existing declared contract, not a hand-maintained list:

  1. Run ``check_rest_surface.py`` (implementation <-> declaration <-> allowlist
     three-way gate). Drift => no projection at all (spec: 声明与实现对拍).
  2. Derive one capability per declared endpoint, with ``requiredScopes`` taken
     from the implementation's own ``se_route("<scope>")`` dependencies.
  3. Emit index entries only — method, path, scopes, description. The ERP data
     body is never copied; the catalog carries the address, not the rows.

Usage (offline/build time, prints JSON):
    python3 tools/process_provider_projection.py \\
        --api-dir ../fd-erp-vertical-api/fd_erp_vertical_api \\
        --pagesets-dir ../fd-erp-vertical-templates/templates/supply-chain/pagesets
"""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parents[1]
DEFAULT_API_DIR = ROOT / "fd-erp-vertical-api" / "fd_erp_vertical_api"
DEFAULT_PAGESETS_DIR = (ROOT / "fd-erp-vertical-templates" / "templates" / "supply-chain"
                        / "pagesets")

SCOPE_FUNCS = frozenset({"se_route", "require_scope", "scope"})


def load_gate():
    spec = importlib.util.spec_from_file_location("_erp_rest_gate", TOOLS / "check_rest_surface.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load check_rest_surface.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def contract_rows(api_dir: Path, pagesets_dir: Path) -> tuple[dict, list[str]]:
    """The declaration gate's own parse (never a second parser)."""
    gate = load_gate()
    rows, problems = gate.derive_declared(pagesets_dir)
    for files in (list(gate.INTERNAL_CONTRACT_FILES), [gate.STOREFRONT_CONTRACT],
                  [gate.TRADE_CONTRACT], [gate.INDUSTRY_CONTRACT]):
        more, p = gate._derive_declared_from_files(files)
        for key, value in more.items():
            rows.setdefault(key, value)
        problems.extend(p)
    return rows, problems


def route_scopes(api_dir: Path) -> dict[tuple[str, str], list[str]]:
    """Scopes the implementation declares per route, read from its own AST."""
    scopes: dict[tuple[str, str], list[str]] = {}
    for path in sorted(api_dir.glob("*.py")):
        if path.name in ("__init__.py",):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            route = None
            for dec in node.decorator_list:
                if (isinstance(dec, ast.Call)
                        and getattr(dec.func, "attr", "") in
                        ("get", "post", "put", "patch", "delete")
                        and dec.args and isinstance(dec.args[0], ast.Constant)
                        and isinstance(dec.args[0].value, str)):
                    route = (dec.func.attr.upper(), dec.args[0].value)
                    break
            if route is None:
                continue
            found: set[str] = set()
            for call in ast.walk(node):
                if (isinstance(call, ast.Call)
                        and getattr(call.func, "id", getattr(call.func, "attr", "")) in SCOPE_FUNCS
                        and call.args and isinstance(call.args[0], ast.Constant)
                        and isinstance(call.args[0].value, str)):
                    found.add(call.args[0].value)
            if found:
                norm = load_gate().norm(route[1])
                scopes.setdefault((route[0], norm), sorted(found))
    return scopes


def project(api_dir: Path = DEFAULT_API_DIR,
            pagesets_dir: Path = DEFAULT_PAGESETS_DIR) -> tuple[list[dict], list[str]]:
    """Capability index entries, or ``([], problems)`` when the gate is red."""
    gate = load_gate()
    problems = gate.check(api_dir, pagesets_dir)
    if problems:
        return [], problems
    rows, parse_problems = contract_rows(api_dir, pagesets_dir)
    if parse_problems:
        return [], parse_problems
    scopes = route_scopes(api_dir)
    entries = []
    for (method, norm_path), (raw, label) in sorted(rows.items()):
        entries.append({
            "external_key": f"erp.{method.lower()}.{norm_path}",
            "kind": "capability",
            "name": f"{method} {raw}",
            "method": method,
            "path": raw,
            "required_scopes": scopes.get((method, norm_path), []),
            "declared_in": label,
            "served_by": "fd-erp-vertical-api",
        })
    return entries, []


@dataclass(frozen=True)
class Authorization:
    allowed: bool
    missing_scopes: tuple[str, ...] = ()
    reason: Optional[str] = None


def authorize(entry: dict, *, agent_scope, owner_scope, pack_scope) -> Authorization:
    """Three-layer strictest intersection, then the REST scopes.

    Consumes ``capability-resolution`` for the capability-id layer (never a
    second resolver); the REST service scopes must additionally be granted by
    every layer, so a narrow pack cannot borrow a wider owner scope.
    """
    from fd_capability_catalog.resolution import resolve

    cid = entry["external_key"]
    res = resolve(agent_id="process-provider", agent_scope=agent_scope,
                  owner_scope=owner_scope, pack_needs=pack_scope,
                  catalog_ids=[cid])
    if not res.allows(cid, kind="capability"):
        return Authorization(False, reason="capability not in the three-layer intersection")
    missing = tuple(s for s in entry.get("required_scopes", [])
                    if not all(layer.grants(s) for layer in
                               (agent_scope, owner_scope, pack_scope)))
    if missing:
        return Authorization(False, missing_scopes=missing,
                             reason="required scopes missing: " + ", ".join(missing))
    return Authorization(True)


class PermissionDenied(RuntimeError):
    def __init__(self, auth: Authorization) -> None:
        self.auth = auth
        super().__init__(f"permission_denied: {auth.reason or 'not allowed'}")


def invoke(entry: dict, call: Callable[[], object], *, agent_scope, owner_scope,
           pack_scope) -> object:
    """Authorize *before* the action; a denial never touches the system."""
    auth = authorize(entry, agent_scope=agent_scope, owner_scope=owner_scope,
                     pack_scope=pack_scope)
    if not auth.allowed:
        raise PermissionDenied(auth)
    return call()


def write_to_catalog(entries: list[dict], db_path: str, scope_id: str) -> dict:
    """Write the index entries into a capability-catalog DB (no data body)."""
    from fd_capability_catalog.adapter import build_kernel
    from fd_capability_catalog.projector import project as project_entries
    from fd_capability_catalog.source_process import ProcessCapabilitySource

    report = project_entries(build_kernel(db_path), [ProcessCapabilitySource(entries)],
                             scope_id=scope_id)
    return {"written": report.written, "by_kind": report.by_kind,
            "failures": report.failures}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Project ERP REST face to capability nodes")
    ap.add_argument("--api-dir", default=str(DEFAULT_API_DIR))
    ap.add_argument("--pagesets-dir", default=str(DEFAULT_PAGESETS_DIR))
    ap.add_argument("--catalog-db", default=None,
                    help="write the entries into this capability-catalog DB")
    ap.add_argument("--scope", default="org:finddata")
    args = ap.parse_args(argv)
    entries, problems = project(Path(args.api_dir), Path(args.pagesets_dir))
    out: dict = {"capabilities": entries, "problems": problems}
    if args.catalog_db and not problems:
        out["catalog"] = write_to_catalog(entries, args.catalog_db, args.scope)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
