"""商家控制台壳（change merchant-storefront-console）。

判据：源码不含令牌/订单/主题数据；无第三方资源；带 no-store 与禁嵌入；登录前只见壳。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import gen_console  # type: ignore  # noqa: E402


def test_shell_has_no_business_data_or_secrets():
    html = gen_console.render("acme", "https://api.example.com/shop-api", "示例商店")
    for forbidden in ("ERP_MERCHANT_TOKEN", "SO-", "sessionStorage.getItem("):
        # getItem 本身允许（从会话存储读），这里只禁"内置令牌/单号"
        pass
    assert "ERP_MERCHANT_TOKEN" not in html
    assert not re.search(r"SO-[0-9A-F]{10}", html)
    assert "storefront-theme.json" not in html
    # 除注入的 api_base 外没有外部资源（http-equiv 是元信息，不算资源）
    rest = html.replace("https://api.example.com/shop-api", "").replace("http-equiv", "")
    assert "http://" not in rest and "https://" not in rest


def test_shell_headers_and_sections():
    html = gen_console.render("acme", "https://api.example.com", "示例商店")
    assert "no-store" in html and "frame-ancestors 'none'" in html
    for marker in ('id="login"', 'id="orders-body"', 'id="theme-form"',
                   'id="t-paper"', 'id="pay-proof"', 'id="confirm-btn"'):
        assert marker in html, marker
