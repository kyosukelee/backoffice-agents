"""実行係。代表が承認した実行計画だけを、模擬の会計システムに書き込む。

実行の前に次の3つを確かめ、1つでも合わなければ何も書き込まない。
1. 計画のハッシュが承認時と同じか（承認後の書き換えを防ぐ）
2. 元データ（請求書・マスタ・契約）が計画を作ったときと同じか
3. 同じ承認ですでに実行していないか（二重実行を防ぐ）

ここでは手元のJSONファイルを模擬の会計システムとして使う。AWS上では DynamoDB に置き換え、
監査ログの更新・削除は IAM で拒否する。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .plan import plan_hash, source_fingerprint
from .schemas import Approval, ExecutionPlan
from .tools import MasterData


class ExecutionRefused(Exception):
    """実行を止めた理由。何も書き込んでいない。"""


class PlanTampered(ExecutionRefused):
    pass


class SourceChanged(ExecutionRefused):
    pass


class AlreadyExecuted(ExecutionRefused):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LocalStore:
    """模擬の会計システムと監査ログ（手元のファイル）。"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.root / "ledger.json"
        self.audit_path = self.root / "audit_log.jsonl"
        if not self.ledger_path.exists():
            self._save({"journals": [], "payments": [], "email_drafts": [], "duplicates": [], "executions": []})

    def load(self) -> dict:
        return json.loads(self.ledger_path.read_text(encoding="utf-8"))

    def _save(self, data: dict) -> None:
        tmp = self.ledger_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.ledger_path)

    def audit(self, actor: str, action: str, target: str, detail: dict | None = None) -> None:
        """監査ログは追記だけ。既存の行を書き換える関数は用意しない。"""
        rec = {"at": _now(), "actor": actor, "action": action, "target": target, "detail": detail or {}}
        with self.audit_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def audit_records(self) -> list[dict]:
        if not self.audit_path.exists():
            return []
        return [json.loads(l) for l in self.audit_path.read_text(encoding="utf-8").splitlines() if l]


def approve(plan: ExecutionPlan, approved_by: str, store: LocalStore,
            viewed_items: list[str] | None = None) -> Approval:
    """代表の承認。承認した時点の計画のハッシュを記録する。"""
    ap = Approval(plan_id=plan.plan_id, plan_hash=plan_hash(plan), approved_by=approved_by, approved_at=_now())
    store.audit(approved_by, "approve", plan.plan_id,
                {"plan_hash": ap.plan_hash, "review_verdict": plan.review.verdict if plan.review else None,
                 "viewed_items": viewed_items or []})
    return ap


def execute(plan: ExecutionPlan, approval: Approval, store: LocalStore, sample_dir: Path) -> dict:
    actor = "実行係"
    # 1. 承認後の書き換え
    current = plan_hash(plan)
    if approval.plan_id != plan.plan_id or approval.plan_hash != current:
        store.audit(actor, "refuse", plan.plan_id, {"reason": "plan_hash_mismatch",
                                                    "approved": approval.plan_hash, "current": current})
        raise PlanTampered("承認後に計画が変わっています。代表の確認に戻します。")
    # 2. 元データの変化
    files = [sample_dir / "scenario1" / "invoices" / i.file for i in plan.items]
    files += MasterData.load(sample_dir).source_files(sample_dir)
    missing = [f.name for f in files if not f.exists()]
    if missing or source_fingerprint(files) != plan.source_fingerprint:
        store.audit(actor, "refuse", plan.plan_id, {"reason": "source_changed", "missing": missing})
        raise SourceChanged("計画を作った後に元データが変わっています。代表の確認に戻します。")
    # 3. 二重実行
    data = store.load()
    execution_id = f"{plan.plan_id}:{current[:16]}"
    if execution_id in data["executions"]:
        store.audit(actor, "refuse", plan.plan_id, {"reason": "already_executed", "execution_id": execution_id})
        raise AlreadyExecuted("この承認による実行はすでに完了しています。")

    counts = {"journals": 0, "payments": 0, "email_drafts": 0, "duplicates": 0}
    for item in plan.items:
        for a in item.actions:
            rec = {"execution_id": execution_id, "invoice_key": item.invoice_key, **a.payload}
            if a.type == "post_journal" and item.decision == "post":
                data["journals"].append(rec); counts["journals"] += 1
            elif a.type == "schedule_payment" and item.decision == "post":
                data["payments"].append(rec); counts["payments"] += 1
            elif a.type == "draft_email":
                data["email_drafts"].append(rec); counts["email_drafts"] += 1
            elif a.type == "record_duplicate":
                data["duplicates"].append(rec); counts["duplicates"] += 1
            else:
                continue
            store.audit(actor, a.type, item.invoice_key, {"execution_id": execution_id})
    data["executions"].append(execution_id)
    store._save(data)
    store.audit(actor, "execute_complete", plan.plan_id, {"execution_id": execution_id, **counts})
    return {"execution_id": execution_id, **counts}
