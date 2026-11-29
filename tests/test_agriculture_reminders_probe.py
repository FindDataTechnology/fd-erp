"""提醒链探针的四态自证（change: add-agriculture-traceability-vertical 5.2）。"""
from __future__ import annotations

import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "tools" / "agriculture_reminders_probe.py"
_spec = importlib.util.spec_from_file_location("_agri_probe", MODULE_PATH)
assert _spec and _spec.loader
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


class _Handler(BaseHTTPRequestHandler):
    payload = {"data": [{"status": "imminent", "safe_after": "2026-12-01"}]}
    status = 200

    def do_GET(self):  # noqa: N802
        body = json.dumps(self.payload).encode()
        self.send_response(self.status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # 静音
        pass


def _serve():
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def test_ok_and_summary(capsys):
    srv, base = _serve()
    try:
        assert probe.main(["--api", base, "--tenant", "t", "--staff", "s",
                           "--json"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["total"] == 1 and out["imminent"] == 1
    finally:
        srv.shutdown()


def test_unconfigured():
    assert probe.main(["--api", "", "--tenant", "", "--staff", ""]) == 2


def test_unreachable():
    assert probe.main(["--api", "http://127.0.0.1:9", "--tenant", "t",
                       "--staff", "s"]) == 3


def test_broken_shape():
    srv, base = _serve()
    try:
        _Handler.payload = {"not": "a list"}
        assert probe.main(["--api", base, "--tenant", "t", "--staff", "s"]) == 1
    finally:
        _Handler.payload = {"data": [{"status": "imminent"}]}
        srv.shutdown()
