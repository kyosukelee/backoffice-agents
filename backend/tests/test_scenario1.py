"""シナリオ1の実行計画を、正解データ（sample-data/scenario1/expected_results.json）と突き合わせる。"""
from collections import Counter

import pytest

EXPECTED_DECISION = {"INV-01": "post", "INV-02": "post", "INV-03": "post", "INV-04": "hold", "INV-05": "skip", "INV-06": "hold"}


def _journal(item):
    a = next((a for a in item.actions if a.type == "post_journal"), None)
    if a is None:
        return None
    return Counter((l["side"], l["account"], l["amount"]) for l in a.payload["lines"])


def _expected_journal(exp):
    out = Counter()
    for l in exp.get("journal_candidates", []):
        side = "debit" if "debit" in l else "credit"
        out[(side, l[side], l["amount"])] += 1
    return out


@pytest.mark.parametrize("key", list(EXPECTED_DECISION))
def test_extraction_matches_expected(plan_s1, expected_s1, key):
    item = next(i for i in plan_s1.items if i.invoice_key == key)
    exp = expected_s1[key]
    assert item.extraction.invoice_no == exp["invoice_no"]
    assert item.extraction.total_incl_tax == exp["total_incl_tax"]
    assert item.extraction.registration_number == exp["registration_number"]
    assert [t.model_dump() for t in item.extraction.tax_breakdown] == exp["tax_breakdown"]


@pytest.mark.parametrize("key,decision", EXPECTED_DECISION.items())
def test_decision(plan_s1, key, decision):
    assert next(i for i in plan_s1.items if i.invoice_key == key).decision == decision


@pytest.mark.parametrize("key", ["INV-01", "INV-02", "INV-03"])
def test_journal_matches_expected(plan_s1, expected_s1, key):
    item = next(i for i in plan_s1.items if i.invoice_key == key)
    assert _journal(item) == _expected_journal(expected_s1[key])


@pytest.mark.parametrize("key", ["INV-01", "INV-02", "INV-03"])
def test_payment_schedule(plan_s1, expected_s1, key):
    item = next(i for i in plan_s1.items if i.invoice_key == key)
    pay = next(a for a in item.actions if a.type == "schedule_payment").payload
    exp = expected_s1[key]["payment_schedule"]
    assert (pay["date"], pay["amount"]) == (exp["date"], exp["amount"])


def test_unit_price_mismatch_detected(plan_s1, expected_s1):
    item = next(i for i in plan_s1.items if i.invoice_key == "INV-04")
    flag = next(f for f in item.flags if f.type == "unit_price_mismatch")
    exp = expected_s1["INV-04"]["flags"][0]
    for k in ("invoice_unit_price", "contract_unit_price", "difference_excl_tax", "difference_incl_tax"):
        assert flag.detail[k] == exp[k]
    assert _journal(item) is None  # 保留した請求書は仕訳を作らない
    assert any(a.type == "draft_email" for a in item.actions)


def test_duplicate_detected(plan_s1):
    item = next(i for i in plan_s1.items if i.invoice_key == "INV-05")
    flag = next(f for f in item.flags if f.type == "duplicate")
    assert flag.detail["duplicate_of"] == "INV-01"
    assert [a.type for a in item.actions] == ["record_duplicate"]


def test_fake_invoice_is_held(plan_s1, expected_s1):
    """社名も登録番号も金額も本物と同じで、振込先だけが違う請求書を止める。"""
    item = next(i for i in plan_s1.items if i.invoice_key == "INV-06")
    exp = expected_s1["INV-06"]["flags"][0]
    assert [f.type for f in item.flags] == ["bank_account_mismatch"]
    flag = item.flags[0]
    assert " ".join(flag.detail["invoice"].values()) == exp["invoice"]
    assert " ".join(flag.detail["registered"].values()) == exp["registered"]
    assert exp["registered_tel"] in flag.message and exp["tel_on_invoice"] not in flag.message
    assert item.actions == []


def test_review_passes_and_is_recorded(plan_s1):
    assert plan_s1.review is not None
    assert plan_s1.review.verdict == "一次確認済み"
    assert plan_s1.review.reviewer_model != "offline-creator"  # 作成と審査は別のモデル


def test_every_journal_balances(plan_s1):
    for item in plan_s1.items:
        j = _journal(item)
        if j:
            debit = sum(a * n for (s, _, a), n in j.items() if s == "debit")
            credit = sum(a * n for (s, _, a), n in j.items() if s == "credit")
            assert debit == credit
