"""Lambda の入口。Step Functions から順に呼ばれる（承認だけは代表が直接呼ぶ）。

1つの Lambda に1つの役割と1つの権限。計画の中身は Step Functions に流さず、run_id だけを渡す。
"""
from __future__ import annotations

import json
import os
import tempfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import boto3

from ..executor import ExecutionRefused, PlanTampered, approve, execute
from ..llm import make_llm
from ..plan import plan_hash
from .store import DynamoStore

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
    store.put_plan(plan, "審査中")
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


def approve_handler(event, _context):
    """代表の承認・差し戻し。代表が画面で見た計画のハッシュと、保存されている計画が同じときだけ受け付ける。"""
    decision = event["decision"]
    if decision not in ("approve", "reject"):
        raise ValueError("decision は approve か reject です")
    if not str(event.get("by", "")).strip():
        raise ValueError("承認者の名前が必要です")
    store = DynamoStore.from_env(event["run_id"])
    plan, item = store.get_plan()
    if item["status"] != WAITING:
        raise ValueError(f"承認待ちではありません（いまの状態：{item['status']}）")
    current = plan_hash(plan)
    if event["plan_hash"] != current:
        raise PlanTampered("表示した計画と、保存されている計画が違います。もう一度内容を確認してください。")
    if plan.review is None:
        raise ValueError("審査が終わっていません")
    if decision == "approve":
        ap = approve(plan, event["by"], store, viewed_items=event.get("viewed_items"))
        store.put_approval(ap)
    else:
        store.audit(event["by"], "reject", plan.plan_id, {"reason": event.get("reason", "")})
    # 再開したとたんに実行係が動くので、状態は再開の前に書く
    store.set_status("承認済み" if decision == "approve" else "差し戻し", task_token="")
    try:
        boto3.client("stepfunctions").send_task_success(
            taskToken=item["task_token"], output=json.dumps({"decision": decision, "plan_hash": current}))
    except Exception:
        store.set_status("再開に失敗", reason="承認の期限（7日）が過ぎている可能性があります")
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
        store.set_status("実行を停止", reason="承認の記録がありません")
        raise ExecutionRefused("承認の記録がありません")
    try:
        with _documents() as root:
            result = execute(plan, approval, store, root)
    except ExecutionRefused as e:
        store.set_status("実行を停止", reason=str(e))
        raise
    store.set_status("実行済み")
    return result
