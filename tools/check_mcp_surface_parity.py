#!/usr/bin/env python3
"""REST 读面 ↔ MCP 读工具 对等闸（change: fix-invoice-read-mcp-parity 2.x）。

守的是「同一能力只在一面存在」这一类事故：发票在 REST 面有完整读投影（申请队列/
回执/抵扣资格/金额核对/台账），而内核 37 个 MCP 工具里零个发票工具——agent 团队能
经 `decide_event` 拍板一条开票申请，却看不见它的状态、金额、谁可抵扣。

`check_rest_surface.py` 判的是「REST 实现 ↔ REST 声明契约」，它做对了自己那件事，
但它只比 REST 对 REST——**两面之间的对等从来没有闸**。本闸补的就是那一步。

判据：每个 REST **读**端点（GET）必须满足其一：
  a) 有对应的 MCP 读工具（在 `surfaces/mcp-read-surface.json` 的 `covers` 里按
     `METHOD /path` 认领），或
  b) 在 `frontend-only` 里显式声明「仅 REST」+ 理由（界面渲染辅助、需要租户页面
     上下文、票据本体不进账本……）。说不出理由的缺口一律红。

**存量走基线、只判新增**（同 `check_concept_routability.py --baseline` 的既有口径）：
本闸上线时已有 140+ 条读端点是历史缺口，一次全红只会让人关掉闸。`baseline.json`
登记它们，闸只判**不在基线里**的新缺口——把「存量天天红」换成「新缺口当场红」。
基线只会缩：一条基线条目若已被 covers/frontend-only 认领，即判红要求撤掉
（否则撤了工具也没人发现它已经不需要了）。

为什么用一份声明文件而不是从 MCP 工具反推：内核工具名与 REST 路径不是一一对应
（一个工具盖多个端点、一个端点被多个工具覆盖），反推必然猜。声明的价值在于——
**加端点的人必须写下一句「它为什么不需要 agent 看见」，或去补一个工具**。两者都
是动作；沉默不是。

退出码：0 通过 / 1 有缺口 / 2 输入缺失（兄弟仓不在场，非通过）。

用法：
    python3 tools/check_mcp_surface_parity.py
    python3 tools/check_mcp_surface_parity.py --self-test
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_API_DIR = ROOT / "fd-erp-vertical-api" / "fd_erp_vertical_api"
DEFAULT_MANIFEST = Path(__file__).resolve().parents[1] / "surfaces" / "mcp-read-surface.json"

#: 不挂在 ERP 主 app 上的独立 ASGI 面（与 check_rest_surface.py 同一排除口径）。
API_FILES_EXCLUDE = {"__init__.py", "agui.py"}


def _norm(path: str) -> str:
    """把 OpenAPI 风格的 `{x}` 与 FastAPI 的 `{x:path}` 归一。门户「同一路由两种写法」
    必须在键上相等，否则同名端点会被判成两条。"""
    out, depth = [], 0
    for ch in path:
        if ch == "{":
            depth = 1
            out.append("{")
        elif ch == "}":
            depth = 0
            out.append("}")
        elif depth:
            continue
        else:
            out.append(ch)
    return "".join(out).rstrip("/") or "/"


def rest_reads(api_dir: Path) -> dict[tuple[str, str], str]:
    """该 API 包里所有 GET 路由：{(GET, norm(path)): 文件名}。"""
    out: dict[tuple[str, str], str] = {}
    for path in sorted(api_dir.glob("*.py")):
        if path.name in API_FILES_EXCLUDE:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as exc:  # 语法错如实报，不静默当零条
            raise SystemExit(f"FAIL: 无法解析 {path.name}：{exc}") from exc
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if not isinstance(dec, ast.Call):
                    continue
                if getattr(dec.func, "attr", "") != "get":
                    continue
                if dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(
                        dec.args[0].value, str):
                    out[("GET", _norm(dec.args[0].value))] = path.name
    return out


def check(api_dir: Path, manifest: dict, baseline: set[str] | None = None) -> list[str]:
    """返回问题清单。`baseline` 里的路由不判缺口（存量），但仍判悬空。"""
    baseline = baseline or set()
    live = rest_reads(api_dir)
    if not live:
        return ["解析到零条 REST 读路由——零行不是通过，是解析器失效"]
    covered = {_norm(k) for k in (manifest.get("covers") or [])}
    frontend = {_norm(k): str(v) for k, v in (manifest.get("frontend-only") or {}).items()}
    problems = []
    live_routes = {r for _, r in live}
    for (method, route), fname in sorted(live.items()):
        if route in covered or route in frontend:
            continue
        if route in baseline:
            continue  # 存量缺口：已登记，只等它被认领或被基线撤销
        problems.append(
            f"{method} {route}（{fname}）既无 MCP 读工具认领，也未声明 frontend-only + 理由")
    # 白名单过期同样判红：声明了却不存在，说明要么端点被删、要么拼错——
    # 两种都让下一个人以为它被对拍过。
    for route in sorted(covered):
        if route not in live_routes:
            problems.append(f"covers 里的 {route} 在实现面不存在（声明悬空，撤掉或改名）")
    for route in sorted(frontend):
        if route not in live_routes:
            problems.append(f"frontend-only 里的 {route} 在实现面不存在（豁免悬空）")
        elif len(frontend[route].strip()) < 8:
            problems.append(f"frontend-only 的 {route} 理由太短，须说明为何 agent 不需要它")
    # 基线只缩：已被认领的条目仍留着，读的人会以为它还需要豁免。
    for route in sorted(baseline):
        if route in covered or route in frontend:
            problems.append(f"baseline 里的 {route} 已被认领，从基线撤掉（基线只缩不长）")
        elif route not in live_routes:
            problems.append(f"baseline 里的 {route} 在实现面不存在（基线悬空）")
    return problems


def self_test() -> int:
    """负例自证：孤儿读端点必红；补工具或加豁免后必绿。"""
    import tempfile
    arms = []

    def arm(name, api_src, manifest, want_ok, baseline=None):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "faces.py").write_text(api_src, encoding="utf-8")
            problems = check(d, manifest, baseline)
            arms.append((name, (not problems) == want_ok, problems))

    src_orphan = (
        "app = 1\n"
        "@app.get('/erp/x/invoices')\n"
        "async def a(): ...\n")
    arm("孤儿读端点 ⇒ 红", src_orphan, {}, False)
    arm("存量基线内的缺口 ⇒ 绿", src_orphan, {}, True, {"/erp/x/invoices"})
    arm("基线条目已被认领 ⇒ 红（基线只缩）", src_orphan,
        {"covers": ["/erp/x/invoices"]}, False, {"/erp/x/invoices"})
    arm("被 MCP 工具认领 ⇒ 绿", src_orphan,
        {"covers": ["/erp/x/invoices"]}, True)
    arm("声明 frontend-only + 理由 ⇒ 绿", src_orphan,
        {"frontend-only": {"/erp/x/invoices": "纯界面渲染辅助，agent 决策不需要它"}}, True)
    arm("frontend-only 无理由 ⇒ 红", src_orphan,
        {"frontend-only": {"/erp/x/invoices": ""}}, False)
    # 旧闸（只判 REST↔REST 声明）对这个臂必绿：它压根不看 MCP 面。这里用同一个
    # 孤儿端点证明新闸的红不是来自语法/输入缺失，而是来自「无工具、无豁免」。
    arm("声明悬空 ⇒ 红", src_orphan,
        {"covers": ["/erp/x/not-there"]}, False)

    bad = [n for n, ok, _ in arms if not ok]
    for n, ok, probs in arms:
        print(("✓" if ok else "✗"), n, "" if ok else probs[:1])
    print(f"\n自证：{len(arms) - len(bad)}/{len(arms)} 通过")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="REST 读面 ↔ MCP 读工具对等闸")
    ap.add_argument("--api-dir", default=str(DEFAULT_API_DIR))
    ap.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--write-baseline", action="store_true",
                    help="把当前缺口写成基线并退出（只在初次上线/人工确认后跑）")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()

    api_dir, manifest_path = Path(args.api_dir), Path(args.manifest)
    if not api_dir.is_dir() or not manifest_path.is_file():
        missing = [str(p) for p in (api_dir, manifest_path) if not p.exists()]
        print(f"SKIP: 输入缺失，无法对拍（缺 {', '.join(missing)}）")
        return 2
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"FAIL: 声明文件读不了：{exc}")
        return 2
    baseline_path = Path(args.manifest).parent / "mcp-read-surface-baseline.json"
    baseline = set()
    if baseline_path.is_file():
        baseline = set(json.loads(baseline_path.read_text(encoding="utf-8")).get("routes") or [])

    if args.write_baseline:
        live = rest_reads(api_dir)
        covered = {_norm(k) for k in (manifest.get("covers") or [])}
        frontend = {_norm(k) for k in (manifest.get("frontend-only") or {})}
        gaps = sorted(r for _, r in live if r not in covered and r not in frontend)
        baseline_path.write_text(json.dumps({"routes": gaps}, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
        print(f"已写入 {len(gaps)} 条存量缺口 → {baseline_path.name}")
        return 0

    problems = check(api_dir, manifest, baseline)
    if problems:
        print(f"FAIL: REST 读面与 MCP 读工具不对等（{len(problems)} 处）：")
        for p in problems:
            print("  " + p)
        return 1
    live = rest_reads(api_dir)
    print(f"OK: {len(live)} 条 REST 读端点全部有归属"
          f"（MCP 工具 {len(manifest.get('covers') or [])}"
          f" + 仅 REST {len(manifest.get('frontend-only') or {})}"
          f" + 存量基线 {len(baseline)}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
