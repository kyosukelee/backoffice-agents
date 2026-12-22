"""手元で一連の流れを動かすためのコマンド。

  backoffice plan     --llm offline --out plan.json        実行計画を作る（エージェント）
  backoffice show     plan.json                            計画と審査結果を表示する
  backoffice approve  plan.json --by "見本 太郎"            代表が承認する
  backoffice execute  plan.json approval.json              実行係が実行する
  backoffice verify   plan.json                            正解データと突き合わせる

AWS上の仕組みを動かすとき（infra/README.md）：
  backoffice aws user / upload / start / show / approve / reject / ledger / audit / reset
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
    print_plan(_load_plan(a.plan))


def print_plan(plan: ExecutionPlan) -> None:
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
                if acct := act.payload.get("account"):
                    print("  振込先 " + " ".join(acct.values()) + "（登録してある口座）")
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


def verify(plan: ExecutionPlan, samples: Path) -> list[str]:
    """正解データとの違いを返す。空なら全部一致。"""
    data = json.loads((samples / "scenario1" / "expected_results.json").read_text(encoding="utf-8"))
    items = {i.invoice_key: i for i in plan.items}
    diffs = []
    for exp in data["invoices"]:
        k, item = exp["key"], items.get(exp["key"])
        if item is None:
            diffs.append(f"{k}：計画にありません")
            continue

        def check(label, got, want):
            if got != want:
                diffs.append(f"{k} {label}：計画 {got} ／ 正解 {want}")
        ex = item.extraction
        check("請求番号", ex.invoice_no, exp["invoice_no"])
        check("登録番号", ex.registration_number, exp["registration_number"])
        check("合計額", ex.total_incl_tax, exp["total_incl_tax"])
        types = {f["type"] for f in exp["flags"]}
        check("扱い", item.decision, "skip" if "duplicate" in types else "hold" if types else "post")
        lines = next((a.payload["lines"] for a in item.actions if a.type == "post_journal"), [])
        want = [("debit" if "debit" in l else "credit", l.get("debit") or l.get("credit"), l["amount"])
                for l in exp.get("journal_candidates", [])]
        check("仕訳", sorted((l["side"], l["account"], l["amount"]) for l in lines), sorted(want))
        pay = next((a.payload for a in item.actions if a.type == "schedule_payment"), None)
        ep = exp.get("payment_schedule")
        check("支払予定", (pay["date"], pay["amount"]) if pay else None, (ep["date"], ep["amount"]) if ep else None)
    return diffs


def cmd_verify(a):
    diffs = verify(_load_plan(a.plan), Path(a.samples))
    if diffs:
        print(f"正解データと{len(diffs)}か所違います")
        for d in diffs:
            print("  " + d)
        raise SystemExit(1)
    print("正解データとすべて一致しました")


def cmd_aws(a):
    from .aws import commands as c
    r = c.Remote(a.region, Path(a.store))
    if a.op == "user":
        if not (a.email and a.name):
            raise SystemExit("--email と --name を指定してください")
        c.user(r, a.email, a.name)
    elif a.op == "upload":
        c.upload(r, Path(a.samples))
    elif a.op == "start":
        c.start(r, a.date)
    elif a.op == "show":
        c.show(r, a.run, print_plan)
        if a.out:
            plan, _ = r.store(r.run_id(a.run)).get_plan()
            Path(a.out).write_text(plan.model_dump_json(indent=2), encoding="utf-8")
    elif a.op in ("approve", "reject"):
        if not a.by:
            raise SystemExit("--by で名前を指定してください")
        if a.op == "reject" and not a.reason:
            raise SystemExit("--reason で理由を指定してください")
        c.decide(r, a.run, a.by, a.op, a.reason)
    elif a.op == "ledger":
        c.ledger(r)
    elif a.op == "audit":
        c.audit(r, a.run)
    elif a.op == "reset":
        c.reset(r)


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
    s = sub.add_parser("verify"); s.add_argument("plan"); s.set_defaults(fn=cmd_verify)
    s = sub.add_parser("aws")
    s.add_argument("op", choices=["user", "upload", "start", "show", "approve", "reject", "ledger", "audit", "reset"])
    s.add_argument("--region", default="ap-southeast-2"); s.add_argument("--run", help="省略すると直近の実行")
    s.add_argument("--date", default="2026-12-04"); s.add_argument("--by"); s.add_argument("--reason", default="")
    s.add_argument("--email"); s.add_argument("--name")
    s.add_argument("--out", help="計画をファイルにも保存する"); s.set_defaults(fn=cmd_aws)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
