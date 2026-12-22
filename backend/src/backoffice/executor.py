"""実行係。代表が承認した実行計画だけを、模擬の会計システムに書き込む。

実行の前に次の3つを確かめ、1つでも合わなければ何も書き込まない。
1. 計画のハッシュが承認時と同じか（承認後の書き換えを防ぐ）
2. 元データ（請求書・マスタ・契約）が計画を作ったときと同じか
3. 同じ承認ですでに実行していないか。また、同じ取引先・請求番号の仕訳がすでにないか（二重登録を防ぐ）

LocalStore は手元のJSONファイルを模擬の会計システムとして使う。AWS上では aws/store.py の DynamoStore を使う。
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


KIND_OF = {"post_journal": "journals", "schedule_payment": "payments",
           "draft_email": "email_drafts", "record_duplicate": "duplicates"}
ACTION_OF = {v: k for k, v in KIND_OF.items()}
ALREADY = "この計画はすでに実行済みか、同じ請求書の仕訳がすでに登録されています。"


def build_records(plan: ExecutionPlan, execution_id: str) -> list[tuple[str, dict]]:
    """実行計画から、模擬会計に書き込む行を作る。仕訳と支払は「登録」と判断した請求書だけ。"""
    out = []
    for item in plan.items:
        for a in item.actions:
            kind = KIND_OF[a.type]
            rec = {"execution_id": execution_id, "invoice_key": item.invoice_key, **a.payload}
            if kind in ("journals", "payments"):
                if item.decision != "post":
                    continue
                # 計画を作り直しても、同じ請求書は1回しか登録できないようにするためのキー
                rec["natural_key"] = f"{item.vendor_id}#{item.extraction.invoice_no}"
            out.append((kind, rec))
    return out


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

    def commit(self, execution_id: str, records: list[tuple[str, dict]], plan_id: str, actor: str) -> None:
        """すべての書き込みをまとめて行う。二重なら何も書かずに AlreadyExecuted を出す。"""
        data = self.load()
        posted = {r["natural_key"] for k in ("journals", "payments") for r in data[k]}
        if execution_id in data["executions"] or any(r.get("natural_key") in posted for _, r in records):
            raise AlreadyExecuted(ALREADY)
        for kind, rec in records:
            data[kind].append(rec)
        data["executions"].append(execution_id)
        self._save(data)
        for kind, rec in records:
            self.audit(actor, ACTION_OF[kind], rec["invoice_key"], {"execution_id": execution_id})

    def audit(self, actor: str, action: str, target: str, detail: dict | None = None) -> None:
        """監査ログは追記だけ。既存の行を書き換える関数は用意しない。"""
        rec = {"at": _now(), "actor": actor, "action": action, "target": target, "detail": detail or {}}
        with self.audit_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def audit_records(self) -> list[dict]:
        if not self.audit_path.exists():
            return []
        return [json.loads(l) for l in self.audit_path.read_text(encoding="utf-8").splitlines() if l]


def approve(plan: ExecutionPlan, approved_by: str, store,
            viewed_items: list[str] | None = None) -> Approval:
    """代表の承認。承認した時点の計画のハッシュを記録する。"""
    ap = Approval(plan_id=plan.plan_id, plan_hash=plan_hash(plan), approved_by=approved_by, approved_at=_now())
    store.audit(approved_by, "approve", plan.plan_id,
                {"plan_hash": ap.plan_hash, "review_verdict": plan.review.verdict if plan.review else None,
                 "viewed_items": viewed_items or []})
    return ap


def execute(plan: ExecutionPlan, approval: Approval, store, sample_dir: Path) -> dict:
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
    # 3. 二重実行（確認と書き込みは commit の中でまとめて行う）
    execution_id = f"{plan.plan_id}:{current[:16]}"
    records = build_records(plan, execution_id)
    try:
        store.commit(execution_id, records, plan.plan_id, actor)
    except AlreadyExecuted:
        store.audit(actor, "refuse", plan.plan_id, {"reason": "already_executed", "execution_id": execution_id})
        raise
    counts = {k: sum(1 for kind, _ in records if kind == k) for k in KIND_OF.values()}
    store.audit(actor, "execute_complete", plan.plan_id, {"execution_id": execution_id, **counts})
    return {"execution_id": execution_id, **counts}
