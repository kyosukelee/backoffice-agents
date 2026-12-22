"""AWS用の Lambda を、AWSの代役（moto）の上で最初から最後まで動かす。"""
import json

import boto3
import pytest
from moto import mock_aws

from backoffice.aws import handlers as h
from backoffice.aws.store import DynamoStore
from backoffice.cli import verify
from backoffice.executor import AlreadyExecuted, ExecutionRefused, PlanTampered, SourceChanged
from conftest import SAMPLES

REGION = "ap-southeast-2"
TABLES = {"PLANS_TABLE": ("run_id", None), "APPROVALS_TABLE": ("run_id", "plan_hash"),
          "LEDGER_TABLE": ("kind", "id"), "AUDIT_TABLE": ("day", "sk")}


class FakeSfn:
    def __init__(self):
        self.sent = []

    def send_task_success(self, taskToken, output):
        self.sent.append((taskToken, json.loads(output)))


@pytest.fixture
def aws(monkeypatch):
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    monkeypatch.setenv("LLM_KIND", "offline")
    monkeypatch.setenv("DOCUMENTS_BUCKET", "docs")
    with mock_aws():
        db = boto3.client("dynamodb")
        for env, (pk, sk) in TABLES.items():
            monkeypatch.setenv(env, env)
            keys = [(pk, "HASH")] + ([(sk, "RANGE")] if sk else [])
            db.create_table(TableName=env, BillingMode="PAY_PER_REQUEST",
                            KeySchema=[{"AttributeName": n, "KeyType": t} for n, t in keys],
                            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n, _ in keys])
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket="docs", CreateBucketConfiguration={"LocationConstraint": REGION})
        for f in [*(SAMPLES / "master").glob("*.json"), SAMPLES / "scenario1" / "contracts.json",
                  *(SAMPLES / "scenario1" / "invoices").glob("*.pdf")]:
            s3.upload_file(str(f), "docs", f.relative_to(SAMPLES).as_posix())
        sfn, real = FakeSfn(), boto3.client
        monkeypatch.setattr(h.boto3, "client", lambda n, *a, **k: sfn if n == "stepfunctions" else real(n, *a, **k))
        yield sfn


def until_approval(run_id):
    h.plan_handler({"run_id": run_id, "processing_date": "2026-12-04"}, None)
    h.review_handler({"run_id": run_id}, None)
    h.request_approval_handler({"run_id": run_id, "task_token": "TOKEN"}, None)
    return DynamoStore.from_env(run_id).get_plan()


def approve_event(run_id, item, **kw):
    return {"run_id": run_id, "plan_hash": item["plan_hash"], "by": "見本 太郎", "decision": "approve",
            "viewed_items": [f"INV-0{n}" for n in range(1, 7)], **kw}


def ledger(kind):
    t = boto3.resource("dynamodb").Table("LEDGER_TABLE")
    return [i for i in t.scan()["Items"] if i["kind"] == kind]


def test_full_flow(aws):
    plan, item = until_approval("r1")
    assert item["status"] == "承認待ち" and plan.review.verdict == "一次確認済み"
    assert verify(plan, SAMPLES) == []
    assert ledger("journals") == []                       # 承認前は何も書かれていない
    h.approve_handler(approve_event("r1", item), None)
    assert aws.sent == [("TOKEN", {"decision": "approve", "plan_hash": item["plan_hash"]})]
    result = h.execute_handler({"run_id": "r1", "plan_hash": item["plan_hash"]}, None)
    assert (result["journals"], result["payments"], result["email_drafts"], result["duplicates"]) == (3, 3, 1, 1)
    assert len(ledger("journals")) == 3
    actions = [i["action"] for i in sorted(boto3.resource("dynamodb").Table("AUDIT_TABLE").scan()["Items"], key=lambda i: i["sk"])]
    assert actions[:4] == ["create_plan", "review", "request_approval", "approve"] and actions[-1] == "execute_complete"


def test_without_approval_nothing_runs(aws):
    _, item = until_approval("r1")
    with pytest.raises(ExecutionRefused):
        h.execute_handler({"run_id": "r1", "plan_hash": item["plan_hash"]}, None)
    assert ledger("journals") == []


def test_plan_changed_after_approval(aws):
    plan, item = until_approval("r1")
    h.approve_handler(approve_event("r1", item), None)
    plan.items[0].actions[1].payload["amount"] += 10_000
    DynamoStore.from_env("r1").put_plan(plan, "承認済み")   # ハッシュの欄ごと書き換えられた場合
    with pytest.raises(PlanTampered):
        h.execute_handler({"run_id": "r1", "plan_hash": item["plan_hash"]}, None)
    assert ledger("journals") == []


def test_source_changed_after_approval(aws):
    _, item = until_approval("r1")
    h.approve_handler(approve_event("r1", item), None)
    boto3.client("s3").put_object(Bucket="docs", Key="scenario1/contracts.json", Body=b"[]")
    with pytest.raises(SourceChanged):
        h.execute_handler({"run_id": "r1", "plan_hash": item["plan_hash"]}, None)
    assert ledger("journals") == []


def test_same_invoices_in_another_run_are_refused(aws):
    for rid in ("r1", "r2"):
        _, item = until_approval(rid)
        h.approve_handler(approve_event(rid, item), None)
        if rid == "r1":
            h.execute_handler({"run_id": rid, "plan_hash": item["plan_hash"]}, None)
        else:
            with pytest.raises(AlreadyExecuted):
                h.execute_handler({"run_id": rid, "plan_hash": item["plan_hash"]}, None)
    assert len(ledger("journals")) == 3 and len(ledger("email_drafts")) == 1


def test_approval_needs_the_plan_the_person_saw(aws):
    _, item = until_approval("r1")
    with pytest.raises(PlanTampered):
        h.approve_handler(approve_event("r1", item, plan_hash="0" * 64), None)
    assert aws.sent == []


def test_reject_then_cannot_approve(aws):
    _, item = until_approval("r1")
    h.approve_handler(approve_event("r1", item, decision="reject", reason="金額を確認したい"), None)
    assert aws.sent[0][1]["decision"] == "reject"
    with pytest.raises(ValueError):
        h.approve_handler(approve_event("r1", item), None)
