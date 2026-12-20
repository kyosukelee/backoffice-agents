"""手元で一連の流れを動かすためのコマンド。

  backoffice plan     --llm offline --out plan.json        実行計画を作る（エージェント）
  backoffice show     plan.json                            計画と審査結果を表示する
  backoffice approve  plan.json --by "見本 太郎"            代表が承認する
  backoffice execute  plan.json approval.json              実行係が実行する
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from . import scenario1
from .executor import ExecutionRefused, LocalStore, approve, execute
from .llm import make_llm
from .plan import plan_hash
from .schemas import Approval, ExecutionPlan

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SAMPLES = REPO_ROOT / "sample-data"
DEFAULT_STORE = REPO_ROOT / ".local-ledger"


def _load_plan(p: str) -> ExecutionPlan:
    return ExecutionPlan.model_validate_json(Path(p).read_text(encoding="utf-8"))


def cmd_plan(a):
    creator, reviewer = make_llm(a.llm, "creator"), make_llm(a.llm, "reviewer")
    plan = scenario1.run(Path(a.samples), date.fromisoformat(a.date), creator, reviewer)
    Path(a.out).write_text(plan.model_dump_json(indent=2), encoding="utf-8")
    for e in plan.events:
        print(e)
    print(f"\n計画を {a.out} に保存しました（ハッシュ {plan_hash(plan)[:16]}…）")


def cmd_show(a):
    plan = _load_plan(a.plan)
    labels = {"post": "登録", "hold": "保留", "skip": "見送り"}
    print(f"実行計画 {plan.plan_id}（{plan.processing_date}）")
    for i in plan.items:
        print(f"\n■ {i.invoice_key} {i.extraction.vendor_name} {i.extraction.total_incl_tax:,}円 → {labels[i.decision]}")
        print(f"  {i.rationale}")
        for f in i.flags:
            print(f"  ⚑[{f.severity}] {f.message}")
        for act in i.actions:
            if act.type == "post_journal":
                for l in act.payload["lines"]:
                    side = "借方" if l["side"] == "debit" else "貸方"
                    print(f"  仕訳 {side} {l['account']} {l['amount']:,}")
            elif act.type == "schedule_payment":
                print(f"  支払予定 {act.payload['date']} {act.payload['amount']:,}円" + (f"（{act.payload['note']}）" if act.payload.get("note") else ""))
            elif act.type == "draft_email":
                print("  メール下書き：\n    " + act.payload["body"].replace("\n", "\n    "))
    if plan.review:
        print(f"\n審査（{plan.review.reviewer_model}）：{plan.review.verdict}")
        for f in plan.review.findings:
            print(f"  [{f.severity}] {f.invoice_key}：{f.message}")


def cmd_approve(a):
    plan = _load_plan(a.plan)
    ap = approve(plan, a.by, LocalStore(Path(a.store)), viewed_items=[i.invoice_key for i in plan.items])
    Path(a.out).write_text(ap.model_dump_json(indent=2), encoding="utf-8")
    print(f"{a.by} が {plan.plan_id} を承認しました（{a.out}）")


def cmd_execute(a):
    plan = _load_plan(a.plan)
    ap = Approval.model_validate_json(Path(a.approval).read_text(encoding="utf-8"))
    try:
        result = execute(plan, ap, LocalStore(Path(a.store)), Path(a.samples))
    except ExecutionRefused as e:
        print(f"実行を止めました：{e}")
        raise SystemExit(1)
    print("実行しました：" + json.dumps(result, ensure_ascii=False))


def main(argv=None):
    p = argparse.ArgumentParser(prog="backoffice")
    p.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    p.add_argument("--store", default=str(DEFAULT_STORE))
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("plan"); s.add_argument("--llm", choices=["offline", "bedrock"], default="offline")
    s.add_argument("--date", default="2026-12-04"); s.add_argument("--out", default="plan.json"); s.set_defaults(fn=cmd_plan)
    s = sub.add_parser("show"); s.add_argument("plan"); s.set_defaults(fn=cmd_show)
    s = sub.add_parser("approve"); s.add_argument("plan"); s.add_argument("--by", required=True)
    s.add_argument("--out", default="approval.json"); s.set_defaults(fn=cmd_approve)
    s = sub.add_parser("execute"); s.add_argument("plan"); s.add_argument("approval"); s.set_defaults(fn=cmd_execute)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
