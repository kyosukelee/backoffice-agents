"""画面のための API。読み取りと「計画を作り始める」だけを受け持つ。

承認・差し戻しは、この Lambda ではなく承認の Lambda（handlers.approve_handler）が直接受ける。
この Lambda には、計画・承認・模擬会計に書き込む権限がない（infra/lib/backoffice-stack.ts）。
"""
from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import ClientError

from .store import DynamoStore, now

LEDGER_KINDS = ("journals", "payments", "email_drafts", "duplicates")
_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def respond(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json; charset=utf-8", "cache-control": "no-store"},
            "body": json.dumps(body, ensure_ascii=False, default=str)}


def person(event: dict) -> str:
    """ログインしている人の名前。代表のグループに入っていなければ断る。トークンの検証は API Gateway が済ませている。"""
    claims = event["requestContext"]["authorizer"]["jwt"]["claims"]
    groups = re.split(r"[\[\]\s,]+", str(claims.get("cognito:groups", "")))   # 「[representative]」という文字列で届く
    if "representative" not in groups:
        raise HttpError(403, "代表として登録されたアカウントではありません。")
    return claims.get("name") or claims.get("email") or claims["sub"]


def run_id_of(event: dict) -> str:
    rid = (event.get("pathParameters") or {}).get("run_id", "")
    if not _RUN_ID.fullmatch(rid):
        raise HttpError(404, "計画が見つかりません。")
    return rid


def body_of(event: dict) -> dict:
    try:
        body = json.loads(event.get("body") or "{}")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HttpError(400, "送られた内容を読み取れません。")
    return body


# Plans の状態 → 画面の状態。Step Functions がまだ動いているときの読み方
_RUNNING = {None: "planning", "審査中": "reviewing", "審査済み": "reviewing", "承認待ち": "waiting", "承認済み": "executing",
            "差し戻し": "rejected", "実行済み": "done", "再開に失敗": "failed",
            "実行を停止": "planning"}   # 承認後の変更を見つけ、計画から作り直している途中
_FINISHED = {"実行済み": "done", "差し戻し": "rejected", "実行を停止": "stopped"}


def state_of(execution_status: str, item: dict | None) -> tuple[str, str]:
    """（画面の状態, 理由）"""
    status, reason = (item or {}).get("status"), (item or {}).get("reason", "")
    if execution_status == "RUNNING":
        return _RUNNING.get(status, "planning"), reason
    if status in _FINISHED:
        return _FINISHED[status], reason
    if status == "承認待ち":
        return "failed", "承認の期限（7日）が過ぎました。"
    return "failed", reason or "途中で止まりました。もう一度計画を作ってください。"


def _iso(t: datetime | None) -> str | None:
    return t.astimezone(timezone.utc).isoformat(timespec="seconds") if t else None


def _summary(run_id: str, started: datetime, execution_status: str, item: dict | None) -> dict:
    state, reason = state_of(execution_status, item)
    return {"run_id": run_id, "started_at": _iso(started), "state": state, "reason": reason}


def _status(store: DynamoStore, run_id: str) -> dict | None:
    return store.plans.get_item(Key={"run_id": run_id}, ProjectionExpression="#s, #r", ConsistentRead=True,
                                ExpressionAttributeNames={"#s": "status", "#r": "reason"}).get("Item")


def list_runs(_event, store: DynamoStore) -> dict:
    execs = boto3.client("stepfunctions").list_executions(
        stateMachineArn=os.environ["STATE_MACHINE_ARN"], maxResults=20)["executions"]
    return {"runs": [_summary(e["name"], e["startDate"], e["status"], _status(store, e["name"])) for e in execs]}


def get_run(event, store: DynamoStore) -> dict:
    rid = run_id_of(event)
    arn = os.environ["STATE_MACHINE_ARN"].replace(":stateMachine:", ":execution:") + ":" + rid
    try:
        ex = boto3.client("stepfunctions").describe_execution(executionArn=arn)
    except ClientError as e:
        if e.response["Error"]["Code"] == "ExecutionDoesNotExist":
            raise HttpError(404, "計画が見つかりません。") from e
        raise
    item = store.plans.get_item(Key={"run_id": rid}, ConsistentRead=True).get("Item")
    out = _summary(rid, ex["startDate"], ex["status"], item)
    # task_token は承認の鍵なので、画面には渡さない
    if item:
        out |= {"plan": json.loads(item["plan"]), "plan_hash": item["plan_hash"],
                **{k: item.get(k) for k in ("creator_model", "decided_by", "decided_at", "reject_reason")}}
    return out


def start_run(event, store: DynamoStore) -> dict:
    """計画を作り始める。AIの利用料がかかるので、同時に2つは動かさない。"""
    sfn, arn = boto3.client("stepfunctions"), os.environ["STATE_MACHINE_ARN"]
    # 差し戻しや実行が済んだ直後は、Step Functions がまだ終わりきっていないことがある。それは待たせない
    running = sfn.list_executions(stateMachineArn=arn, statusFilter="RUNNING", maxResults=20)["executions"]
    if any(state_of("RUNNING", _status(store, e["name"]))[0] not in ("rejected", "done", "failed") for e in running):
        raise HttpError(409, "進行中か、承認待ちの計画があります。先にそちらを終えてください。")
    by, started = person(event), datetime.now(timezone.utc)
    rid = f"s1-{started:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
    sfn.start_execution(stateMachineArn=arn, name=rid,
                        input=json.dumps({"processing_date": os.environ["PROCESSING_DATE"]}))
    store.run_id = rid
    store.audit(by, "start_run", rid)
    return _summary(rid, started, "RUNNING", None)


def invoice_url(event, store: DynamoStore) -> dict:
    """請求書のPDFを5分だけ開けるURL。ファイル名は画面から受け取らず、計画に書かれたものを使う。"""
    store.run_id = run_id_of(event)
    try:
        plan, _ = store.get_plan()
    except KeyError as e:
        raise HttpError(404, "計画が見つかりません。") from e
    item = next((i for i in plan.items if i.invoice_key == event["pathParameters"].get("key")), None)
    if item is None:
        raise HttpError(404, "請求書が見つかりません。")
    region = os.environ["AWS_REGION"]
    s3 = boto3.client("s3", region_name=region, endpoint_url=f"https://s3.{region}.amazonaws.com",
                      config=Config(signature_version="s3v4"))
    return {"url": s3.generate_presigned_url("get_object", ExpiresIn=300, Params={
        "Bucket": os.environ["DOCUMENTS_BUCKET"], "Key": f"scenario1/invoices/{item.file}",
        "ResponseContentType": "application/pdf", "ResponseContentDisposition": "inline"})}


def _query(table, limit: int | None = None, **kw) -> list[dict]:
    rows: list[dict] = []
    while True:
        resp = table.query(**kw)
        rows += resp["Items"]
        if "LastEvaluatedKey" not in resp or (limit and len(rows) >= limit):
            return rows[:limit]
        kw["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def records(_event, store: DynamoStore, limit: int = 100, days: int = 30) -> dict:
    """模擬会計の中身と、新しい順の監査ログ（直近30日・100件まで）。"""
    out = {k: [json.loads(i["record"]) for i in _query(store.ledger, KeyConditionExpression=Key("kind").eq(k))]
           for k in LEDGER_KINDS}
    audit, day = [], datetime.fromisoformat(now())
    for _ in range(days):
        if len(audit) >= limit:
            break
        audit += _query(store.audit_table, limit - len(audit), ScanIndexForward=False,
                        KeyConditionExpression=Key("day").eq(day.date().isoformat()))
        day -= timedelta(days=1)
    return out | {"audit": [{**{k: i[k] for k in ("at", "run_id", "actor", "action", "target")}, "id": i["sk"],
                             "detail": json.loads(i["detail"])} for i in audit]}


ROUTES = {"GET /api/runs": list_runs, "POST /api/runs": start_run, "GET /api/runs/{run_id}": get_run,
          "GET /api/runs/{run_id}/invoices/{key}": invoice_url, "GET /api/records": records}


def web_handler(event, _context):
    try:
        person(event)
        return respond(200, ROUTES[event["routeKey"]](event, DynamoStore.from_env()))
    except HttpError as e:
        return respond(e.status, {"message": e.message})
    except Exception:
        import traceback
        traceback.print_exc()   # 詳しい内容はログだけに残し、画面には出さない
        return respond(500, {"message": "処理に失敗しました。時間をおいて、もう一度試してください。"})
