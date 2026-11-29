#!/usr/bin/env python3
"""测量发布面并写回 publish-record.json（change: harden-erp-delivery-evidence 2.2）。

只做一件事：对配置了 URL 的面发一次 GET，把 live/measured_at/revalidate_by 写回。
没有 URL 的面保持原值（未测），不伪造 false。

用法：
    python3 fd-erp/tools/measure_publish_surfaces.py            # 测量并写回
    python3 fd-erp/tools/measure_publish_surfaces.py --dry-run  # 只打印
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RECORD = ROOT / "fd-erp-vertical-templates" / "publish-record.json"

#: 可自动测量的面：key → URL。新增面先在这里登记，再跑。
URLS = {
    "erp-site.domain": "https://erp.finddatatech.cloud/",
    "official-web.erp-docs-path": "https://www.finddatatech.cloud/erp-docs/",
}
REVALIDATE_DAYS = 90


def measure(url: str, *, timeout: float = 12.0, opener=urllib.request.urlopen) -> tuple[bool, str]:
    try:
        with opener(url, timeout=timeout) as resp:
            code = int(getattr(resp, "status", 0) or resp.getcode())
            size = len(resp.read(1 << 16))
        ok = 200 <= code < 400
        return ok, f"GET {url} → {code}, first {size} bytes"
    except urllib.error.HTTPError as exc:
        return False, f"GET {url} → {exc.code}"
    except Exception as exc:  # noqa: BLE001 — 网络错误如实记录，不判 live
        return False, f"GET {url} → {type(exc).__name__}: {exc}"


def run(*, dry_run: bool = False) -> dict:
    data = json.loads(RECORD.read_text(encoding="utf-8"))
    surfaces = data.get("surfaces") or {}
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    due = (date.today() + timedelta(days=REVALIDATE_DAYS)).isoformat()
    for key, url in URLS.items():
        if key not in surfaces:
            continue
        ok, detail = measure(url)
        surfaces[key].update({"live": ok, "measured_at": now,
                              "revalidate_by": due, "measure": detail})
    if not dry_run:
        RECORD.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n",
                          encoding="utf-8")
    return {"surfaces": {k: surfaces.get(k) for k in URLS}, "written": not dry_run}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="测量发布面")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    out = run(dry_run=args.dry_run)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
