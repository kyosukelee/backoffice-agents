"""実行係の安全装置：承認後の書き換え・元データの変化・二重実行で必ず止まること。"""
from datetime import date

import pytest

from backoffice import scenario1
from backoffice.executor import AlreadyExecuted, LocalStore, PlanTampered, SourceChanged, approve, execute
from backoffice.llm import make_llm


@pytest.fixture
def plan_copy(samples_copy):
    return scenario1.run(samples_copy, date(2026, 12, 4), make_llm("offline", "creator"),
                         make_llm("offline", "reviewer"))


def test_execute_approved_plan(plan_copy, samples_copy, tmp_path):
    store = LocalStore(tmp_path / "ledger")
    ap = approve(plan_copy, "見本 太郎", store)
    result = execute(plan_copy, ap, store, samples_copy)
    assert result["journals"] == 3          # 登録3件
    assert result["payments"] == 3
    assert result["email_drafts"] == 1      # INV-04 の確認メール
    assert result["duplicates"] == 1        # INV-05
    ledger = store.load()
    assert {j["invoice_key"] for j in ledger["journals"]} == {"INV-01", "INV-02", "INV-03"}


def test_tampered_plan_is_refused(plan_copy, samples_copy, tmp_path):
    store = LocalStore(tmp_path / "ledger")
    ap = approve(plan_copy, "見本 太郎", store)
    # 承認後に支払額を書き換える
    item = plan_copy.items[0]
    pay = next(a for a in item.actions if a.type == "schedule_payment")
    pay.payload["amount"] += 10_000
    with pytest.raises(PlanTampered):
        execute(plan_copy, ap, store, samples_copy)
    assert store.load()["journals"] == []   # 何も書き込まれていない


def test_changed_source_is_refused(plan_copy, samples_copy, tmp_path):
    store = LocalStore(tmp_path / "ledger")
    ap = approve(plan_copy, "見本 太郎", store)
    # 承認後に契約の単価が書き換わった
    p = samples_copy / "scenario1" / "contracts.json"
    p.write_text(p.read_text(encoding="utf-8").replace('"unit_price": 3000', '"unit_price": 3300'), encoding="utf-8")
    with pytest.raises(SourceChanged):
        execute(plan_copy, ap, store, samples_copy)
    assert store.load()["journals"] == []


def test_double_execution_is_refused(plan_copy, samples_copy, tmp_path):
    store = LocalStore(tmp_path / "ledger")
    ap = approve(plan_copy, "見本 太郎", store)
    execute(plan_copy, ap, store, samples_copy)
    with pytest.raises(AlreadyExecuted):
        execute(plan_copy, ap, store, samples_copy)
    assert len(store.load()["journals"]) == 3


def test_audit_log_records_every_step(plan_copy, samples_copy, tmp_path):
    store = LocalStore(tmp_path / "ledger")
    ap = approve(plan_copy, "見本 太郎", store)
    execute(plan_copy, ap, store, samples_copy)
    actions = [r["action"] for r in store.audit_records()]
    assert actions[0] == "approve"
    assert actions[-1] == "execute_complete"
    assert actions.count("post_journal") == 3
    assert store.audit_records()[0]["actor"] == "見本 太郎"


def test_replanned_invoices_cannot_be_posted_twice(plan_copy, samples_copy, tmp_path):
    """文面などが違う計画を作り直して承認しても、同じ請求書は二重に登録されない。"""
    store = LocalStore(tmp_path / "ledger")
    execute(plan_copy, approve(plan_copy, "見本 太郎", store), store, samples_copy)
    again = plan_copy.model_copy(deep=True)
    again.items[0].rationale = "作り直した計画"
    with pytest.raises(AlreadyExecuted):
        execute(again, approve(again, "見本 太郎", store), store, samples_copy)
    assert len(store.load()["journals"]) == 3
