"""会社ルールと制度のルール。数値は rules.json から読む。"""
from __future__ import annotations

import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

_RULES_PATH = Path(__file__).with_name("rules.json")


@lru_cache(maxsize=1)
def rules() -> dict:
    return json.loads(_RULES_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 営業日
def is_bank_closed(d: date) -> bool:
    r = rules()
    if d.weekday() >= 5:
        return True
    if d.strftime("%m-%d") in r["bank_closed_month_days"]:
        return True
    return d.isoformat() in r["national_holidays"]["dates"]


def previous_business_day(d: date) -> date:
    """支払日が金融機関の休業日なら前営業日にずらす（会社ルール）。"""
    while is_bank_closed(d):
        d -= timedelta(days=1)
    return d


_TAX_OFFICE_CLOSED = {"12-29", "12-30", "12-31", "01-01", "01-02", "01-03"}


def next_tax_business_day(d: date) -> date:
    """国税の期限が土日・祝日・年末年始（12月29日〜1月3日）なら、その翌日以後の平日にずらす。"""
    while (d.weekday() >= 5 or d.isoformat() in rules()["national_holidays"]["dates"]
           or d.strftime("%m-%d") in _TAX_OFFICE_CLOSED):
        d += timedelta(days=1)
    return d


# ---------------------------------------------------------------- 税
def withholding_tax(base: int) -> int:
    """報酬・料金の源泉徴収税額（1円未満切り捨て）。"""
    w = rules()["withholding"]
    if base <= w["threshold"]:
        return base * w["rate_up_to_threshold_per_10000"] // 10000
    over = base - w["threshold"]
    return over * w["rate_over_threshold_per_10000"] // 10000 + w["threshold"] * w["rate_up_to_threshold_per_10000"] // 10000


def transitional_ratio_percent(d: date) -> int:
    """適格請求書がない仕入れの、経過措置による控除割合（%）。"""
    for p in rules()["transitional_deduction"]:
        if date.fromisoformat(p["from"]) <= d <= date.fromisoformat(p["to"]):
            return p["ratio_percent"]
    return 0


def tax_from_breakdown(base: int, rate: int) -> int:
    return base * rate // 100
