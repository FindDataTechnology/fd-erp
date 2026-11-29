#!/usr/bin/env python3
"""ACP 店面对真实环境演练（模拟外部 agent，change acp-checkout-surface）。

链路：发现文档 → 建会话（REST）→ complete（seller-backed，应仍未到账）
      → 商家登记到账（令牌）→ 再查（completed）→ 跨店会话 404。

判据全部取响应体字段，不看 HTTP 200 了事。退出码 0 全通 / 1 不成立（点名）/ 2 判不出。
用法：
  python3 fd-erp/tools/acp_agent_probe.py --base https://erp.finddatatech.cloud \\
      --tenant acme --merchant-token "$ERP_MERCHANT_TOKEN" [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid

BUYER = {"name": "ACP 探针买家", "phone": "13800000088"}


def _req(method: str, url: str, body: dict | None = None,
         headers: dict | None = None, timeout: int = 20) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    h = {"content-type": "application/json"} if data else {}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except json.JSONDecodeError:
            return e.code, {}
    except (urllib.error.URLError, TimeoutError) as e:
        raise SystemExit(f"判不出：连不上 {url}（{e}）")


def probe(base: str, tenant: str, merchant_token: str,
          catalog_base: str | None = None) -> dict:
    base = base.rstrip("/")
    cat_base = (catalog_base or (base + "/shop-api")).rstrip("/")
    steps: list[dict] = []

    status, disc = _req("GET", f"{base}/.well-known/acp.json")
    ok1 = (status == 200 and disc.get("protocol", {}).get("name") == "acp"
           and "checkout" in disc.get("capabilities", {}).get("services", [])
           and "mcp" in disc.get("transports", []))
    steps.append({"step": "1-discovery", "ok": ok1, "status": status,
                  **({} if ok1 else {"reason": disc})})
    if not ok1:
        return {"ok": False, "steps": steps}

    status, catalog = _req("GET", f"{cat_base}/shop/{tenant}/products?limit=2")
    items = [p.get("productId") for p in (catalog.get("data") or [])
             if p.get("productId")][:2]
    if not items:
        steps.append({"step": "1b-catalog", "ok": False,
                      "reason": "该店没有可售商品，无法建会话"})
        return {"ok": False, "steps": steps}
    # 域级发现只代表默认店；优先用单店发现（同一主机多店时的正确基址）。
    status, store_disc = _req("GET", f"{cat_base}/shop/{tenant}/acp")
    if status != 200:
        store_disc = {}
    disc_base = (store_disc.get("data", {}).get("api_base_url")
                 or disc.get("api_base_url") or "").rstrip("/")
    sessions = (disc_base if f"/shop/{tenant}/" in disc_base
                else f"{base}/shop-api/shop/{tenant}/acp")
    status, made = _req("POST", f"{sessions}/checkout_sessions",
                        {"line_items": [{"item_id": code, "quantity": 1}
                                        for code in items],
                         "buyer": BUYER},
                        {"idempotency-key": f"acp-probe-{uuid.uuid4().hex[:10]}"})
    view = made.get("data") or {}
    ok2 = (status == 201 and str(view.get("id", "")).startswith("SO-")
           and view.get("status") == "ready_for_payment"
           and view.get("totals"))
    steps.append({"step": "2-create", "ok": ok2, "status": status,
                  "session": view.get("id"), "total": view.get("totals"),
                  **({} if ok2 else {"reason": made.get("error") or made})})
    if not ok2:
        return {"ok": False, "steps": steps}
    sid = view["id"]
    amount = str(view["totals"][-1]["amount"] / 100)

    status, comp = _req("POST", f"{sessions}/checkout_sessions/{sid}/complete")
    cd = comp.get("data") or {}
    ok3 = status == 200 and cd.get("status") == "ready_for_payment"
    steps.append({"step": "3-complete-handoff", "ok": ok3, "status": status,
                  "state": cd.get("status"),
                  **({} if ok3 else {"reason": comp.get("error") or comp})})

    status, paid = _req("POST", f"{cat_base}/shop/{tenant}/merchant/orders/{sid}/payment",
                        {"amount": amount, "proofRef": f"acp-probe-{sid}"},
                        {"X-ERP-Tenant": tenant,
                         "X-ERP-Merchant-Token": merchant_token})
    ok4 = status == 200 and (paid.get("data") or {}).get("received") is True
    steps.append({"step": "4-merchant-records-payment", "ok": ok4, "status": status,
                  **({} if ok4 else {"reason": paid.get("error") or paid})})

    status, after = _req("GET", f"{sessions}/checkout_sessions/{sid}")
    ad = after.get("data") or {}
    ok5 = status == 200 and ad.get("status") == "completed"
    steps.append({"step": "5-session-completed", "ok": ok5, "status": status,
                  "state": ad.get("status"),
                  **({} if ok5 else {"reason": after.get("error") or after})})

    status, _ = _req("GET", f"{sessions.rsplit('/acp', 1)[0]}/acp/checkout_sessions/{sid}"
                     .replace(f"/shop/{tenant}/", f"/shop/{tenant}-other/"))
    ok6 = status == 404
    steps.append({"step": "6-cross-store-404", "ok": ok6, "status": status})

    return {"ok": all(s["ok"] for s in steps), "session": sid, "steps": steps}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ACP 面演练（模拟外部 agent）")
    ap.add_argument("--base", required=True)
    ap.add_argument("--tenant", required=True)
    ap.add_argument("--merchant-token", default="")
    ap.add_argument("--catalog-base",
                    default=None,
                    help="商品读面基址（缺省 base+/shop-api；测试环境两处路径不同）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if not args.merchant_token:
        print("判不出：缺 --merchant-token")
        return 2
    result = probe(args.base, args.tenant, args.merchant_token, args.catalog_base)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(f"{'ACP 全通' if result['ok'] else 'ACP 未通'} —— {args.tenant}")
        for s in result["steps"]:
            print(f"  {'ok' if s['ok'] else 'x '} {s['step']}",
                  json.dumps({k: v for k, v in s.items() if k not in ('step', 'ok')},
                             ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
