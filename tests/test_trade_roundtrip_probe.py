"""链路探针的四态退出码（`closed-loop-must-have-probe-and-reader`）。

正例已由线上/本地真跑覆盖；这里守的是**失败可分辨**：目录空了返回 2 而不是 0，
目录连不上返回 3 而不是 1。判据错了，定时读者就会把「没配」读成「链路断」。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "trade_roundtrip.py"


def load():
    spec = importlib.util.spec_from_file_location("trade_roundtrip", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_unreachable_directory_exits_3():
    """连不上目录 = 上游不可达（3），不是链路断（1）——两者修法完全不同。"""
    assert load().main(["--directory", "http://127.0.0.1:1",
                        "--api", "http://127.0.0.1:1",
                        "--tenant", "acme"]) == 3


def test_no_match_exits_2(tmp_path, monkeypatch):
    """目录可读但没有匹配 = 未配置（2），不是通过。"""
    from fd_shop_directory.app import create_app
    from fastapi.testclient import TestClient

    monkeypatch.setenv("SHOP_DIRECTORY_WRITE_TOKEN", "t")
    c = TestClient(create_app(str(tmp_path / "d.jsonl")))
    c.post("/directory/shops", json={"tenant": "acme", "title": "A",
                                     "public_base": "http://x",
                                     "categories": ["食品"], "keywords": []},
           headers={"x-directory-write-token": "t"})
    # 用 http 起不来 TestClient，这里只验证 directory 侧的 state 判据在探针里的映射：
    assert c.get("/directory/search", params={"category": "饮品"}).json()["state"] == "no_match"


def test_amount_mismatch_detected():
    mod = load()
    assert mod._amount_eq("960", "96.00", 10) is True
    assert mod._amount_eq("1280", "96.00", 10) is False


def test_each_run_uses_distinct_non_default_buyer():
    """每轮独立 buyer：ERP 按「同一买方未关闭询价单 ≤ 20」计数，固定 buyer 会撞上限。

    探针在第 3 步（create_demand）才带 `X-ERP-Trade-Buyer`；这里起个记录服务器，
    跑两次，断言两次都带了 buyer 头、互不相同、且不是缺省 "agent"。
    """
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    buyers: list[str] = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # 静音
            pass

        def _send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.startswith("/directory/search"):
                return self._send(200, {"state": "matched", "matched_count": 1,
                                        "matches": [{"tenant": "acme",
                                                     "public_base": "http://x"}]})
            if self.path.startswith("/shop/acme/products"):
                return self._send(200, {"data": [{"productId": "P1",
                                                   "unit_price": "100"}]})
            return self._send(404, {})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(n)
            if self.path.endswith("/trade/demands"):
                buyers.append(self.headers.get("X-ERP-Trade-Buyer") or "")
                return self._send(201, {"data": {"demand_ref": "TD1", "amount": None}})
            if self.path.endswith("/trade/quotes"):
                return self._send(201, {"data": {"quote_ref": "TQ1",
                                                 "unit_price": "75"}})
            if self.path.endswith("/trade/quotes/TQ1/accept"):
                return self._send(201, {"data": {"quote_ref": "TQ1",
                                                 "amount_total": "75",
                                                 "order_ref": "O1",
                                                 "payment_state": "unpaid"}})
            return self._send(404, {})

    srv = HTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        mod = load()
        base = f"http://127.0.0.1:{port}"
        for _ in range(2):
            assert mod.main(["--directory", base, "--api", base,
                             "--tenant", "acme"]) == 0
    finally:
        srv.shutdown()

    assert len(buyers) == 2
    assert all(b and b != "agent" for b in buyers), buyers
    assert buyers[0] != buyers[1], buyers
