"""店面快照翻页（change fix-storefront-transaction-consistency §6）。

判据：501 件可售商品 → 快照 products 长度 = 501（旧实现单次 limit=500，静默丢 1）。

用本地 HTTP 桩模拟真实读面的分页契约（data/total/truncated/offset），不连真店面。
"""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import collect_storefront_snapshot as css


def _make_catalog(n: int) -> list[dict]:
    return [{"productId": f"P{i:04d}", "title": f"商品{i}", "unit_price": "1"} for i in range(n)]


class _Handler(BaseHTTPRequestHandler):
    catalog: list[dict] = []

    def log_message(self, *a):  # 静默
        pass

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path.endswith("/products"):
            offset = int((q.get("offset") or ["0"])[0])
            limit = int((q.get("limit") or ["500"])[0])
            window = self.catalog[offset:offset + limit]
            body = {"ok": True, "data": window, "total": len(self.catalog),
                    "offset": offset, "limit": limit,
                    "truncated": offset + len(window) < len(self.catalog)}
        elif u.path.endswith("/payment-instructions") or u.path.endswith("/storefront-profile"):
            body = {"ok": True, "data": {}}
        else:
            self.send_response(404); self.end_headers(); return
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture()
def store(monkeypatch):
    catalog = _make_catalog(501)
    _Handler.catalog = catalog
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()


def test_snapshot_paginates_past_500(store, tmp_path):
    out = tmp_path / "snap.json"
    rc = css.main(["--base-url", store, "--tenant", "acme", "--out", str(out)])
    assert rc == 0, rc
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert len(rec["products"]) == 501, len(rec["products"])
    ids = {p["productId"] for p in rec["products"]}
    assert "P0500" in ids, "第 501 件被静默丢了"
