"""DynamoDB の保存先。

テーブルは役割ごとに4つに分け、どの Lambda がどれに書けるかを IAM で分ける（infra/lib/backoffice-stack.ts）。
- Plans     計画・審査結果・状態
- Approvals 代表の承認。書けるのは承認の Lambda だけ
- Ledger    模擬の会計システム。書けるのは実行係の Lambda だけ
- Audit     監査ログ。更新と削除は IAM で拒否する
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from ..executor import ACTION_OF, ALREADY, AlreadyExecuted
from ..plan import plan_hash
from ..schemas import Approval, ExecutionPlan


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _ser(item: dict) -> dict:
    s = TypeSerializer()
    return {k: s.serialize(v) for k, v in item.items()}


class DynamoStore:
    def __init__(self, plans: str, approvals: str, ledger: str, audit: str, run_id: str = "-"):
        self.db = boto3.client("dynamodb")
        res = boto3.resource("dynamodb")
        self.plans, self.approvals = res.Table(plans), res.Table(approvals)
        self.ledger, self.audit_table = res.Table(ledger), res.Table(audit)
        self.run_id = run_id

    @classmethod
    def from_env(cls, run_id: str = "-") -> "DynamoStore":
        e = os.environ
        return cls(e["PLANS_TABLE"], e["APPROVALS_TABLE"], e["LEDGER_TABLE"], e["AUDIT_TABLE"], run_id)

    # ------------------------------------------------------------ 計画
    def put_plan(self, plan: ExecutionPlan, status: str, **fields) -> None:
        self.plans.put_item(Item={"run_id": self.run_id, "plan": plan.model_dump_json(), "plan_hash": plan_hash(plan),
                                  "status": status, "updated_at": now(), **fields})

    def get_plan(self) -> tuple[ExecutionPlan, dict]:
        item = self.plans.get_item(Key={"run_id": self.run_id}, ConsistentRead=True).get("Item")
        if item is None:
            raise KeyError(f"計画が見つかりません：{self.run_id}")
        return ExecutionPlan.model_validate_json(item["plan"]), item

    def set_status(self, status: str, expect: str | None = None, **fields) -> None:
        """expect を渡すと、いまの状態がそれと同じときだけ書き換える。"""
        names, values, sets = {}, {}, []
        for i, (k, v) in enumerate({"status": status, "updated_at": now(), **fields}.items()):
            names[f"#{i}"], values[f":{i}"] = k, v
            sets.append(f"#{i} = :{i}")
        cond = {}
        if expect is not None:
            values[":expect"] = expect
            cond["ConditionExpression"] = "#0 = :expect"   # #0 は status
        self.plans.update_item(Key={"run_id": self.run_id}, UpdateExpression="SET " + ", ".join(sets),
                               ExpressionAttributeNames=names, ExpressionAttributeValues=values, **cond)

    # ------------------------------------------------------------ 承認
    def put_approval(self, ap: Approval) -> None:
        self.approvals.put_item(Item={"run_id": self.run_id, **ap.model_dump()})

    def get_approval(self, hash_: str) -> Approval | None:
        item = self.approvals.get_item(Key={"run_id": self.run_id, "plan_hash": hash_}, ConsistentRead=True).get("Item")
        return Approval.model_validate({k: v for k, v in item.items() if k != "run_id"}) if item else None

    # ------------------------------------------------------------ 監査ログ
    def _audit_item(self, actor: str, action: str, target: str, detail: dict | None) -> dict:
        at = now()
        return {"day": at[:10], "sk": f"{at}#{uuid.uuid4().hex}", "at": at, "run_id": self.run_id, "actor": actor,
                "action": action, "target": target, "detail": json.dumps(detail or {}, ensure_ascii=False)}

    def audit(self, actor: str, action: str, target: str, detail: dict | None = None) -> None:
        self.audit_table.put_item(Item=self._audit_item(actor, action, target, detail),
                                  ConditionExpression="attribute_not_exists(sk)")

    # ------------------------------------------------------------ 模擬会計への書き込み
    def commit(self, execution_id: str, records: list[tuple[str, dict]], plan_id: str, actor: str) -> None:
        """実行の印・仕訳・支払予定・監査ログを1つのトランザクションで書く。全部書けるか、何も書かないか。"""
        def put(table, item, key):
            return {"Put": {"TableName": table.name, "Item": _ser(item),
                            "ConditionExpression": "attribute_not_exists(#k)", "ExpressionAttributeNames": {"#k": key}}}
        ops = [put(self.ledger, {"kind": "executions", "id": execution_id, "run_id": self.run_id, "plan_id": plan_id,
                                 "executed_at": now()}, "id")]
        for kind, rec in records:
            # 仕訳と支払予定は取引先＋請求番号がキーなので、同じ請求書は2回書けない
            id_ = rec.get("natural_key") or f"{execution_id}#{rec['invoice_key']}"
            ops.append(put(self.ledger, {"kind": kind, "id": id_, "run_id": self.run_id,
                                         "record": json.dumps(rec, ensure_ascii=False)}, "id"))
            ops.append(put(self.audit_table, self._audit_item(actor, ACTION_OF[kind], rec["invoice_key"],
                                                              {"execution_id": execution_id}), "sk"))
        if len(ops) > 100:
            raise ValueError("1回で実行できる件数（DynamoDBのトランザクションの上限）を超えています")
        try:
            self.db.transact_write_items(TransactItems=ops)
        except ClientError as e:
            reasons = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
            if "ConditionalCheckFailed" in reasons:
                raise AlreadyExecuted(ALREADY) from e
            raise
