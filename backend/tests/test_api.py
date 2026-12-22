"""画面のための API を、API Gateway から届く形のまま動かす。"""
import json
from datetime import datetime, timezone

import boto3
import pytest
from botocore.exceptions import ClientError

from backoffice.aws import api, handlers as h
from backoffice.aws.store import DynamoStore
from test_aws import aws, ledger, until_approval  # noqa: F401

ARN = "arn:aws:states:ap-southeast-2:111111111111:stateMachine:Flow"
ALL = [f"INV-0{n}" for n in range(1, 7)]


@pytest.fixture
def web(aws, monkeypatch):  # noqa: F811
    monkeypatch.setenv("STATE_MACHINE_ARN", ARN)
    monkeypatch.setenv("PROCESSING_DATE", "2026-12-04")
    monkeypatch.setenv("AWS_REGION", "ap-southeast-2")
    execs = {}

    def start_execution(stateMachineArn, name, input):
        execs[name] = {"name": name, "status": "RUNNING", "startDate": datetime.now(timezone.utc), "input": input}

    def list_executions(stateMachineArn, maxResults, statusFilter=None):
        rows = [e for e in execs.values() if statusFilter in (None, e["status"])]
        return {"executions": sorted(rows, key=lambda e: e["startDate"], reverse=True)[:maxResults]}

    def describe_execution(executionArn):
        name = executionArn.split(":")[-1]
        if name not in execs:
            raise ClientError({"Error": {"Code": "ExecutionDoesNotExist"}}, "DescribeExecution")
        return execs[name]
    aws.start_execution, aws.list_executions, aws.describe_execution = start_execution, list_executions, describe_execution
    aws.execs = execs
    return aws


def call(route, body=None, groups="[representative]", handler=api.web_handler, **path):
    event = {"routeKey": route, "pathParameters": path, "body": json.dumps(body) if body is not None else None,
             "requestContext": {"authorizer": {"jwt": {"claims": {"sub": "u1", "name": "見本 太郎", "cognito:groups": groups}}}}}
    r = handler(event, None)
    return r["statusCode"], json.loads(r["body"])


def decide(run_id, **body):
    return call("POST /api/runs/{run_id}/decision", body, handler=h.approve_handler, run_id=run_id)


def begin(web):
    status, run = call("POST /api/runs")
    assert status == 200 and run["state"] == "planning"
    until_approval(run["run_id"])
    return run["run_id"], call("GET /api/runs/{run_id}", run_id=run["run_id"])[1]


def test_from_start_to_records(web):
    rid, run = begin(web)
    assert run["state"] == "waiting" and len(run["plan"]["items"]) == 6 and run["creator_model"] == "offline-creator"
    assert "TOKEN" not in json.dumps(run)                                  # 承認の鍵は画面に渡さない
    assert decide(rid, decision="approve", plan_hash=run["plan_hash"], viewed_items=ALL)[0] == 200
    h.execute_handler({"run_id": rid, "plan_hash": run["plan_hash"]}, None)
    web.execs[rid]["status"] = "SUCCEEDED"
    assert call("GET /api/runs")[1]["runs"][0]["state"] == "done"
    rec = call("GET /api/records")[1]
    assert [len(rec[k]) for k in api.LEDGER_KINDS] == [3, 3, 1, 1]
    assert rec["audit"][0]["action"] == "execute_complete" and rec["audit"][-1]["action"] == "start_run"
    approve = next(a for a in rec["audit"] if a["action"] == "approve")
    assert approve["actor"] == "見本 太郎" and approve["detail"]["viewed_items"] == ALL


def test_name_in_body_is_ignored(web):
    rid, run = begin(web)
    decide(rid, decision="approve", plan_hash=run["plan_hash"], viewed_items=ALL, by="別の人")
    assert call("GET /api/runs/{run_id}", run_id=rid)[1]["decided_by"] == "見本 太郎"


@pytest.mark.parametrize("groups", ["", "[]", "[staff]", "[not_representative]"])
def test_only_representative(web, groups):
    rid, run = begin(web)
    assert call("GET /api/runs", groups=groups)[0] == 403
    assert call("x", {"decision": "approve", "plan_hash": run["plan_hash"], "viewed_items": ALL}, groups=groups,
                handler=h.approve_handler, run_id=rid)[0] == 403
    assert web.sent == []


def test_cannot_approve_unopened_items(web):
    rid, run = begin(web)
    status, body = decide(rid, decision="approve", plan_hash=run["plan_hash"], viewed_items=ALL[:5])
    assert status == 409 and "開いていない" in body["message"] and web.sent == []


def test_second_click_is_refused_and_does_not_break_the_first(web):
    rid, run = begin(web)
    ok = dict(decision="approve", plan_hash=run["plan_hash"], viewed_items=ALL)
    assert decide(rid, **ok)[0] == 200 and decide(rid, **ok)[0] == 409
    assert len(web.sent) == 1 and call("GET /api/runs/{run_id}", run_id=rid)[1]["state"] == "executing"


def test_simultaneous_clicks(web, monkeypatch):
    """2つの承認が、どちらも「承認待ち」を読んだ後に書き込もうとした場合。"""
    rid, run = begin(web)
    stale = DynamoStore.from_env(rid).get_plan()
    ok = dict(decision="approve", plan_hash=run["plan_hash"], viewed_items=ALL)
    assert decide(rid, **ok)[0] == 200
    monkeypatch.setattr(DynamoStore, "get_plan", lambda self: stale)
    assert decide(rid, **ok)[0] == 409 and len(web.sent) == 1


def test_reject_needs_reason(web):
    rid, run = begin(web)
    assert decide(rid, decision="reject", plan_hash=run["plan_hash"], reason=" ")[0] == 409
    assert decide(rid, decision="reject", plan_hash=run["plan_hash"], reason="金額を確認したい")[0] == 200
    web.execs[rid]["status"] = "SUCCEEDED"
    got = call("GET /api/runs/{run_id}", run_id=rid)[1]
    assert (got["state"], got["reject_reason"]) == ("rejected", "金額を確認したい")
    assert ledger("journals") == []


def test_one_run_at_a_time(web):
    rid, run = begin(web)
    assert call("POST /api/runs")[0] == 409
    decide(rid, decision="reject", plan_hash=run["plan_hash"], reason="やり直し")
    assert web.execs[rid]["status"] == "RUNNING"          # Step Functions が終わりきる前でも、次を始められる
    assert call("POST /api/runs")[0] == 200


def test_invoice_url_only_for_files_in_the_plan(web):
    rid, _ = begin(web)
    status, body = call("GET /api/runs/{run_id}/invoices/{key}", run_id=rid, key="INV-06")
    assert status == 200 and body["url"].startswith("https://s3.ap-southeast-2.amazonaws.com/docs/scenario1/invoices/INV-06")
    assert call("GET /api/runs/{run_id}/invoices/{key}", run_id=rid, key="../../master/vendors.json")[0] == 404


def test_unknown_run(web):
    assert call("GET /api/runs/{run_id}", run_id="nothing")[0] == 404
    assert decide("nothing", decision="reject", plan_hash="x", reason="r")[0] == 409


@pytest.mark.parametrize("ex,status,want", [
    ("RUNNING", None, "planning"), ("FAILED", None, "failed"), ("RUNNING", "審査中", "reviewing"),
    ("RUNNING", "実行を停止", "planning"), ("FAILED", "実行を停止", "stopped"), ("TIMED_OUT", "承認待ち", "failed")])
def test_state(ex, status, want):
    assert api.state_of(ex, {"status": status} if status else None)[0] == want
