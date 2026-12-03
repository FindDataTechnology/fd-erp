"""超时关单用真实时间戳（change fix-storefront-transaction-consistency §4）。

判据：
- 有 ordered_at（含时刻）的两单同日不同时刻，TTL=12h 只关先下的那单；
- 无 ordered_at 的存量单（只有日期）走降级分支并被点名，不崩。

旧实现：所有单都按 day（date-only）算 → 同日两单被当成同一 UTC 午夜，判定相同；
且无 ordered_at 时静默当精确时间戳、不点名。
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import close_stale_unpaid as cs


NOW = datetime(2026, 12, 3, 18, 0, tzinfo=timezone.utc)


def _o(ref, ordered_at, status="pending", pay="awaiting_payment"):
    return {"order_ref": ref, "ordered_at": ordered_at,
            "status": status, "payment_state": pay}


def test_only_the_earlier_same_day_order_closes():
    """两单同一 UTC 日期、不同时刻。date-only 口径两单都落到该日 00:00 →
    距 now 都是 18h，要么都关要么都不关；真实时刻口径只有先下的那单超 12h。"""
    orders = [
        _o("SO-EARLY", "2026-12-03T05:00:00+00:00"),  # 13h 前 → 超 12h
        _o("SO-LATE", "2026-12-03T12:00:00+00:00"),   # 6h 前 → 未超
    ]
    closed = cs.select_stale(orders, 12, now=NOW)
    assert closed == ["SO-EARLY"], closed
    # 反证 date-only 的错判：把两单的 ordered_at 换成纯日期时，按旧口径会一起判
    # （同一 UTC 午夜），说明这两单确实同「日期」而是靠时刻区分的。
    legacy = [_o("SO-EARLY", "2026-12-03"), _o("SO-LATE", "2026-12-03")]
    degraded: list[str] = []
    both = cs.select_stale(legacy, 12, now=NOW, degraded=degraded)
    assert both == ["SO-EARLY", "SO-LATE"], \
        f"纯日期口径下两单应同判（这正是漂移的来源），实得 {both}"
    assert sorted(degraded) == ["SO-EARLY", "SO-LATE"], degraded


def test_legacy_date_only_order_is_degraded_and_named():
    orders = [_o("SO-LEGACY", "2026-12-01")]  # 只有日期
    degraded: list[str] = []
    closed = cs.select_stale(orders, 12, now=NOW, degraded=degraded)
    assert "SO-LEGACY" in closed
    assert degraded == ["SO-LEGACY"], degraded


def test_paid_or_confirmed_untouched():
    orders = [_o("SO-PAID", "2026-12-01T00:00:00+00:00", pay="received"),
              _o("SO-OK", "2026-12-01T00:00:00+00:00", status="confirmed")]
    assert cs.select_stale(orders, 12, now=NOW) == []
