"""多店发布脚本（change storefront-multi-tenant-publishing）。

判据：清单校验逐条点名；一家失败不覆盖别家且索引不收；默认店复制到 /shop/；
索引复核对坏地址判红。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import publish_storefront as ps  # type: ignore  # noqa: E402


def _tenants(tmp_path: Path, tenants: list[dict]) -> Path:
    p = tmp_path / "tenants.json"
    p.write_text(json.dumps({"schema": "storefront-tenants/v1", "tenants": tenants}))
    return p


def test_load_rejects_missing_api_base(tmp_path):
    with pytest.raises(SystemExit) as exc:
        ps._load(_tenants(tmp_path, [{"tenant": "a"}]))
    assert "api_base" in str(exc.value)


def test_load_rejects_duplicate(tmp_path):
    with pytest.raises(SystemExit) as exc:
        ps._load(_tenants(tmp_path, [
            {"tenant": "a", "api_base": "x"}, {"tenant": "a", "api_base": "y"}]))
    assert "重复" in str(exc.value)


def test_main_failure_isolated_and_not_in_index(tmp_path, monkeypatch):
    site = tmp_path / "shop"
    monkeypatch.setattr(ps, "SITE_ROOT", site)
    monkeypatch.setattr(ps, "SNAP_DIR", tmp_path / "snaps")

    def fake_collect(tenant):
        return (tenant["tenant"] == "good"), ("" if tenant["tenant"] == "good" else "连不上")

    def fake_generate(tenant):
        out = site / tenant["tenant"]
        out.mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text(f"<html>{tenant['tenant']}</html>", encoding="utf-8")
        (out / "merchant").mkdir(exist_ok=True)
        (out / "merchant" / "index.html").write_text("<html>console</html>", encoding="utf-8")
        if tenant.get("default"):
            site.mkdir(parents=True, exist_ok=True)
            (site / "index.html").write_text((out / "index.html").read_text(), encoding="utf-8")
        return True, ""

    monkeypatch.setattr(ps, "collect", fake_collect)
    monkeypatch.setattr(ps, "generate", fake_generate)
    cfg = _tenants(tmp_path, [
        {"tenant": "good", "title": "好店", "default": True, "api_base": "x"},
        {"tenant": "bad", "title": "坏店", "api_base": "y"}])

    code = ps.main(["--tenants", str(cfg), "--no-publish"])
    assert code == 1
    index = json.loads((site / "shops.json").read_text())
    assert [s["tenant"] for s in index["shops"]] == ["good"]
    assert (site / "good" / "index.html").is_file()
    assert (site / "index.html").read_text() == "<html>good</html>"   # 默认店复制
    assert not (site / "bad").exists()


def test_check_index_red_on_bad_page(tmp_path, monkeypatch):
    site = tmp_path / "shop"
    site.mkdir(parents=True)
    (site / "shops.json").write_text(json.dumps({"shops": [
        {"tenant": "a", "url": "/shop/a/"},
        {"tenant": "b", "url": "/shop/b/"},
    ]}))
    monkeypatch.setattr(ps, "SITE_ROOT", site)

    def fake_get(url):
        if url.endswith("/shop/a/"):
            return 200, "text/html; charset=utf-8"
        if "/products" in url:
            return 200, "application/json"
        return 404, "text/html"

    monkeypatch.setattr(ps, "_get", fake_get)
    assert ps.check_index("https://example.test") == 1


def test_check_index_green(tmp_path, monkeypatch):
    site = tmp_path / "shop"
    site.mkdir(parents=True)
    (site / "shops.json").write_text(json.dumps({"shops": [
        {"tenant": "a", "url": "/shop/a/"},
        {"tenant": "b", "url": "/shop/b/"},
    ]}))
    monkeypatch.setattr(ps, "SITE_ROOT", site)
    monkeypatch.setattr(ps, "_get", lambda url: (200, "text/html") if url.endswith("/")
                        else (200, "application/json"))
    assert ps.check_index("https://example.test") == 0


def test_stores_page_lists_available_and_empty():
    page = ps.render_stores_page([
        {"tenant": "a", "title": "A 店", "url": "/shop/a/", "categories": ["饮品"]},
        {"tenant": "b<script>", "title": "<b>", "url": "/shop/b/", "categories": []},
    ], "2026-11-30T00:00:00+00:00")
    assert 'href="/shop/a/"' in page and "A 店" in page
    assert "&lt;b&gt;" in page and "b&lt;script&gt;" in page    # 值被转义（script 标签本身合法）
    empty = ps.render_stores_page([], "t")
    assert "当前没有可用的店" in empty


# ---- storefront-static-hardening ----

def test_load_rejects_illegal_tenant(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"tenants": [
        {"tenant": "../evil", "api_base": "https://x"}]}), encoding="utf-8")
    with pytest.raises(SystemExit):
        ps._load(p)


def test_redirect_html_points_to_default_shop():
    h = ps._redirect_html("/shop/acme/")
    assert "url=/shop/acme/" in h
    assert 'location.replace("/shop/acme/")' in h
    assert 'rel="canonical" href="/shop/acme/"' in h
