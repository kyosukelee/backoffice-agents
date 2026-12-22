"""Lambda の入口。Step Functions から順に呼ばれる（承認だけは代表が直接呼ぶ）。

1つの Lambda に1つの役割と1つの権限。計画の中身は Step Functions に流さず、run_id だけを渡す。
"""
from __future__ import annotations

import json
import os
import tempfile
import traceback
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

from ..executor import ExecutionRefused, PlanTampered, approve, execute
from ..llm import make_llm
from ..plan import plan_hash
from .store import DynamoStore, now

WAITING = "承認待ち"


@contextmanager
def _documents():
    """書類とマスタを S3 から一時フォルダへ取り出す。"""
    s3, bucket = boto3.client("s3"), os.environ["DOCUMENTS_BUCKET"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
            for obj in page.get("Contents", []):
                dst = root / obj["Key"]
                dst.parent.mkdir(parents=True, exist_ok=True)
                s3.download_file(bucket, obj["Key"], str(dst))
        if not list(root.glob("scenario1/invoices/*.pdf")):
            raise FileNotFoundError("S3に請求書がありません。先に backoffice aws upload を実行してください。")
        yield root


def _llm(role: str):
    return make_llm(os.environ.get("LLM_KIND", "bedrock"), role)


def plan_handler(event, _context):
    """作成エージェント。"""
    from ..scenario1 import create_plan
    store = DynamoStore.from_env(event["run_id"])
    with _documents() as root:
        llm = _llm("creator")
        plan = create_plan(root, date.fromisoformat(event["processing_date"]), llm)
    store.put_plan(plan, "審査中", creator_model=llm.model_id)
    store.audit("作成エージェント", "create_plan", plan.plan_id, {"plan_hash": plan_hash(plan), "model": llm.model_id})
    return {"plan_id": plan.plan_id}


def review_handler(event, _context):
    """審査エージェント。計画の中身が変わっていないことを確かめてから、審査結果だけを付ける。"""
    from ..scenario1 import review_plan
    store = DynamoStore.from_env(event["run_id"])
    plan, item = store.get_plan()
    with _documents() as root:
        reviewed = review_plan(root, plan, _llm("reviewer"))
    if plan_hash(reviewed) != item["plan_hash"]:
        raise RuntimeError("審査で計画の中身が変わっています")
    store.set_status("審査済み", plan=reviewed.model_dump_json())
    store.audit("審査エージェント", "review", plan.plan_id,
                {"verdict": reviewed.review.verdict, "findings": len(reviewed.review.findings),
                 "model": reviewed.review.reviewer_model})
    return {"verdict": reviewed.review.verdict}


def request_approval_handler(event, _context):
    """代表の承認を待つ状態にする。Step Functions は承認の Lambda が答えるまで止まる。"""
    store = DynamoStore.from_env(event["run_id"])
    plan, _ = store.get_plan()
    store.set_status(WAITING, task_token=event["task_token"])
    store.audit("司令塔", "request_approval", plan.plan_id)


class NotAcceptable(ValueError):
    """承認・差し戻しを受け付けられない理由。画面にそのまま出せる文にする。"""


def approve_handler(event, _context):
    """代表の承認・差し戻し。画面からは API Gateway 経由、コマンドからは直接呼ばれる。"""
    if "requestContext" not in event:
        return decide(event)
    from .api import HttpError, body_of, person, respond, run_id_of
    try:
        body = body_of(event)
        # 承認者の名前は、送られてきた内容ではなくログインの情報から取る
        result = decide({**{k: body.get(k) for k in ("plan_hash", "decision", "reason", "viewed_items")},
                         "run_id": run_id_of(event), "by": person(event)})
        return respond(200, result)
    except HttpError as e:
        return respond(e.status, {"message": e.message})
    except (NotAcceptable, PlanTampered) as e:
        return respond(409, {"message": str(e)})
    except Exception:
        traceback.print_exc()
        return respond(500, {"message": "受け付けられませんでした。画面を読み込み直して、状態を確認してください。"})


def decide(event: dict) -> dict:
    """見た計画のハッシュと、保存されている計画が同じときだけ受け付ける。"""
    decision, by, reason = event["decision"], str(event.get("by") or "").strip(), str(event.get("reason") or "").strip()
    if decision not in ("approve", "reject"):
        raise NotAcceptable("承認か差し戻しを選んでください。")
    if not by:
        raise NotAcceptable("承認者の名前が必要です。")
    if decision == "reject" and not reason:
        raise NotAcceptable("差し戻す理由を書いてください。")
    if len(reason) > 1000:
        raise NotAcceptable("理由は1000文字までにしてください。")
    store = DynamoStore.from_env(event["run_id"])
    try:
        plan, item = store.get_plan()
    except KeyError as e:
        raise NotAcceptable("計画が見つかりません。") from e
    if item["status"] != WAITING:
        raise NotAcceptable(f"承認待ちではありません（いまの状態：{item['status']}）。")
    current = plan_hash(plan)
    if event["plan_hash"] != current:
        raise PlanTampered("表示した計画と、保存されている計画が違います。もう一度内容を確認してください。")
    if plan.review is None:
        raise NotAcceptable("審査が終わっていません。")
    viewed = event.get("viewed_items") or []
    if decision == "approve" and {i.invoice_key for i in plan.items} - set(viewed):
        raise NotAcceptable("まだ開いていない請求書があります。すべて確認してから承認してください。")
    # 先に状態を進めた1回だけを通す（ボタンの二度押しや、別の画面からの同時の承認を防ぐ）。
    # 再開したとたんに実行係が動くので、状態は再開の前に書く
    try:
        store.set_status("承認済み" if decision == "approve" else "差し戻し", expect=WAITING, task_token="",
                         decided_by=by, decided_at=now(), reject_reason=reason if decision == "reject" else "")
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            raise NotAcceptable("すでに承認か差し戻しが済んでいます。") from e
        raise
    try:
        if decision == "approve":
            store.put_approval(approve(plan, by, store, viewed_items=viewed))
        else:
            store.audit(by, "reject", plan.plan_id, {"reason": reason})
    except Exception:
        store.set_status(WAITING, task_token=item["task_token"], decided_by="", decided_at="", reject_reason="")
        raise
    try:
        boto3.client("stepfunctions").send_task_success(
            taskToken=item["task_token"], output=json.dumps({"decision": decision, "plan_hash": current}))
    except Exception:
        store.set_status("再開に失敗", reason="承認の期限（7日）が過ぎている可能性があります。")
        raise
    return {"plan_id": plan.plan_id, "decision": decision}


def execute_handler(event, _context):
    """実行係。模擬の会計システムに書き込めるのはこの Lambda だけ。"""
    store = DynamoStore.from_env(event["run_id"])
    plan, _ = store.get_plan()
    # 承認の記録は、承認の Lambda しか書けないテーブルから、代表が承認したハッシュで引く
    approval = store.get_approval(event["plan_hash"])
    if approval is None:
        store.audit("実行係", "refuse", plan.plan_id, {"reason": "no_approval"})
        store.set_status("実行を停止", reason="承認の記録がありません。")
        raise ExecutionRefused("承認の記録がありません")
    try:
        with _documents() as root:
            result = execute(plan, approval, store, root)
    except ExecutionRefused as e:
        store.set_status("実行を停止", reason=str(e))
        raise
    store.set_status("実行済み")
    return result
