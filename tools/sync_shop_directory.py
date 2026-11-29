#!/usr/bin/env python3
"""把店面店索引同步进店目录（change storefront-multi-tenant-publishing 收口）。

目录只存指针（tenant/标题/公开地址/类目/关键词），价格与商品永远回原店读。
本脚本把 `site/shop/shops.json` 投影成目录条目，按 tenant 幂等 upsert；
`--prune` 只撤回「发布清单里有、本次索引里没有」的店，不动目录里的其它店。

用法（能访问目录服务的机器/容器内）：
  SHOP_DIRECTORY_WRITE_TOKEN=... python3 fd-erp/tools/sync_shop_directory.py \\
      --directory-url http://10.43.149.64 \\
      [--index site/shop/shops.json] [--base-url https://erp.finddatatech.cloud] [--prune]
退出码：0 全部成功 / 1 有失败（点名）/ 2 判不出（索引或参数缺失）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

FD_ERP = Path(__file__).resolve().parents[1]
INDEX = FD_ERP / "site" / "shop" / "shops.json"
TENANTS = FD_ERP / "shared" / "storefront-tenants.json"


def entries_from(index: dict, base_url: str) -> list[dict]:
    base = base_url.rstrip("/")
    out = []
    for shop in index.get("shops") or []:
        out.append({"tenant": shop["tenant"],
                    "title": shop.get("title") or shop["tenant"],
                    "public_base": base + shop["url"],
                    "categories": shop.get("categories") or [],
                    "keywords": []})
    return out


def _post(url: str, token: str, body: dict) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 method="POST",
                                 headers={"content-type": "application/json",
                                          "x-directory-write-token": token})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except json.JSONDecodeError:
            return exc.code, {}


def _get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, {}
    except (urllib.error.URLError, TimeoutError):
        return 0, {}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="店面索引 → 店目录同步")
    ap.add_argument("--index", default=str(INDEX))
    ap.add_argument("--index-url", default=None,
                    help="从公开地址读取店索引（集群内定时读者用）")
    ap.add_argument("--tenants", default=str(TENANTS))
    ap.add_argument("--directory-url", default=os.environ.get("SHOP_DIRECTORY_URL", ""))
    ap.add_argument("--base-url", default="https://erp.finddatatech.cloud")
    ap.add_argument("--write-token", default=os.environ.get("SHOP_DIRECTORY_WRITE_TOKEN", ""))
    ap.add_argument("--prune", action="store_true",
                    help="撤回发布清单里存在、本次索引里没有的店")
    args = ap.parse_args(argv)

    if not args.directory_url or not args.write_token:
        print("判不出：缺 --directory-url 或 SHOP_DIRECTORY_WRITE_TOKEN")
        return 2
    try:
        if args.index_url:
            with urllib.request.urlopen(args.index_url, timeout=20) as r:
                index = json.loads(r.read().decode("utf-8"))
        else:
            index = json.loads(Path(args.index).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, urllib.error.URLError, TimeoutError) as exc:
        print(f"判不出：读不到店索引（{exc}）")
        return 2

    base = args.directory_url.rstrip("/")
    rows = entries_from(index, args.base_url)
    failed = 0
    for row in rows:
        status, body = _post(f"{base}/directory/shops", args.write_token, row)
        ok = status == 200 and body.get("ok") is not False
        print(f"{'ok' if ok else 'x '} upsert {row['tenant']} → {row['public_base']}"
              f"（{status}）")
        failed += 0 if ok else 1

    if args.prune:
        try:
            cfg = json.loads(Path(args.tenants).read_text(encoding="utf-8"))
            published = {t["tenant"] for t in cfg.get("tenants") or []}
        except (OSError, json.JSONDecodeError):
            published = set()
        active = {r["tenant"] for r in rows}
        for tenant in sorted(published - active):
            status, _ = _post(f"{base}/directory/shops/{tenant}/revoke",
                              args.write_token, {})
            print(f"{'ok' if status == 200 else 'x '} revoke {tenant}（{status}）")
            failed += 0 if status == 200 else 1

    status, listed = _get(f"{base}/directory/shops")
    if status == 200:
        have = {s.get("tenant") for s in listed.get("data") or []}
        missing = [r["tenant"] for r in rows if r["tenant"] not in have]
        print(f"目录读面：{len(have)} 家；本次索引缺 {missing or '无'}")
        failed += len(missing)
    else:
        print(f"目录读面不可读（{status}）——同步结果未复核")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
