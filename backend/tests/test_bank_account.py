"""振込先の口座：登録してある口座と違えば、作成側も審査側も止めること。"""
from datetime import date

import pytest

from backoffice import scenario1
from backoffice.llm import make_llm
from backoffice.llm import offline
from backoffice.tools import MasterData, check_bank_account
from conftest import SAMPLES

MASTER = MasterData.load(SAMPLES)


def _vendor(name):
    return MASTER.find_vendor(name)


@pytest.fixture
def swapped(monkeypatch):
    """INV-03（サンプル通信）の口座番号だけが差し替えられた請求書を、作成側・審査側の両方に読ませる。"""
    real = offline.parse_invoice_pdf

    def parse(pdf_bytes, names):
        ex = real(pdf_bytes, names)
        if ex.invoice_no == "DT-26110587":
            ex.bank_account.number = "9999999"
        return ex
    monkeypatch.setattr(offline, "parse_invoice_pdf", parse)
    return scenario1.run(SAMPLES, date(2026, 12, 4), make_llm("offline", "creator"), make_llm("offline", "reviewer"))


def test_all_samples_have_registered_accounts(plan_s1):
    for i in plan_s1.items:
        if i.invoice_key == "INV-06":  # 振込先を差し替えた偽の請求書
            continue
        assert i.extraction.bank_account is not None
        assert not any(f.type == "bank_account_mismatch" for f in i.flags)


def test_payment_uses_registered_account(plan_s1):
    pay = [a.payload for i in plan_s1.items for a in i.actions if a.type == "schedule_payment"]
    assert len(pay) == 3
    for p in pay:
        assert " ".join(p["account"].values()) == _vendor(p["vendor"])["bank"]


def test_swapped_account_is_held_by_both_sides(swapped):
    item = next(i for i in swapped.items if i.invoice_key == "INV-03")
    flag = next(f for f in item.flags if f.type == "bank_account_mismatch")
    assert flag.detail["fields"] == ["number"] and _vendor("サンプル通信株式会社")["tel"] in flag.message
    assert item.decision == "hold" and item.actions == []      # 支払いも、送り主への返信の下書きも作らない
    assert swapped.review.verdict == "一次確認済み"             # 審査側も独立に hold と判断して一致


@pytest.mark.parametrize("change,ok", [
    ({"holder": "サンプルツウシン(カ"}, True), ({"holder": "サンプルツゥシン（カ"}, True), ({"account_type": "普通預金"}, True),
    ({"number": "００００００４"}, True), ({"number": "4"}, False), ({"holder": "サンプルツウシン（カ）"}, True), ({"holder": "サンプルツウシン"}, True),
    ({"bank": "見本銀行"}, False), ({"branch": "駅前支店"}, False)])
def test_only_notation_differences_are_allowed(plan_s1, change, ok):
    ex = next(i for i in plan_s1.items if i.invoice_key == "INV-03").extraction.model_copy(deep=True)
    ex.bank_account = ex.bank_account.model_copy(update=change)
    assert (check_bank_account(_vendor("サンプル通信株式会社"), ex) == []) is ok


def test_holder_only_difference_is_noted_but_not_blocked(plan_s1):
    ex = next(i for i in plan_s1.items if i.invoice_key == "INV-03").extraction.model_copy(deep=True)
    ex.bank_account.holder = "サンプルツウシンサービス"
    flags = check_bank_account(_vendor("サンプル通信株式会社"), ex)
    assert [f.type for f in flags] == ["account_holder_differs"] and "account_holder_differs" not in scenario1.BLOCKING


def test_missing_account_is_noted_but_not_blocked(plan_s1):
    ex = plan_s1.items[0].extraction.model_copy(update={"bank_account": None})
    assert [f.type for f in check_bank_account(_vendor("サンプル商事株式会社"), ex)] == ["no_bank_account"]
