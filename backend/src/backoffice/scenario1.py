"""シナリオ1：請求書の処理。

司令塔 → 書類読み取り → 法務 → 経理 → 総務 → 計画のとりまとめ → 審査 の順に LangGraph で動かす。
どのエージェントも書き込みはしない。出力は実行計画（ExecutionPlan）で、実行は代表の承認後に実行係が行う。
"""
from __future__ import annotations

import calendar
import json
import operator
import re
from datetime import date
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from . import rules as R
from .llm import LLM
from .plan import source_fingerprint
from .schemas import (Action, ExecutionPlan, Flag, InvoiceExtraction, JournalLine, PlanItem, ReviewFinding,
                      ReviewResult)
from .tools import MasterData, check_arithmetic, check_bank_account, check_prices, check_registration, find_duplicate, registered_account

BLOCKING = {"unit_price_mismatch", "bank_account_mismatch", "extraction_inconsistent", "registration_not_found", "item_not_in_contract",
            "no_contract", "unknown_vendor"}


class State(TypedDict, total=False):
    sample_dir: str
    processing_date: date
    files: list[str]
    extractions: dict[str, InvoiceExtraction]
    vendor_ids: dict[str, str | None]
    flags: dict[str, list[Flag]]
    journals: dict[str, list[JournalLine]]
    actions: dict[str, list[Action]]
    plan: ExecutionPlan
    events: Annotated[list[str], operator.add]


def _key(path: Path) -> str:
    m = re.match(r"(INV-\d+)", path.name)
    return m.group(1) if m else path.stem


def _service_month(period: str | None) -> tuple[int, int] | None:
    m = re.search(r"(\d{4})年(\d{1,2})月", period or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def build_graph(master: MasterData, creator: LLM):
    accounts = R.rules()["chart_of_accounts"]["expense"]

    # ------------------------------------------------------------ 司令塔
    def conductor(state: State):
        files = sorted(Path(state["sample_dir"], "scenario1", "invoices").glob("*.pdf"))
        return {"files": [str(f) for f in files],
                "events": [f"[司令塔] 請求書{len(files)}件を受け付け、読み取り→法務→経理→総務の順に割り振り"]}

    # ------------------------------------------------------------ 書類読み取り
    def reader(state: State):
        extractions, flags = {}, {}
        for f in map(Path, state["files"]):
            k = _key(f)
            ex = creator.extract_invoice(f.read_bytes(), f.name, master.vendor_names())
            extractions[k] = ex
            flags[k] = check_arithmetic(ex)
        return {"extractions": extractions, "flags": flags,
                "events": [f"[書類読み取り] {len(extractions)}件を読み取り、金額の整合性を確認"]}

    # ------------------------------------------------------------ 法務
    def legal(state: State):
        flags = {k: list(v) for k, v in state["flags"].items()}
        vendor_ids, seen = {}, {}
        for k, ex in sorted(state["extractions"].items()):
            v = master.find_vendor(ex.vendor_name)
            vendor_ids[k] = v["id"] if v else None
            if v is None:
                flags[k].append(Flag(type="unknown_vendor", severity="高",
                                     message=f"「{ex.vendor_name}」は取引先マスタにありません。"))
                continue
            # 二重送付でも見る。口座だけ差し替えた「再送」に気づけるようにするため
            flags[k] += check_bank_account(v, ex)
            dup = find_duplicate(ex, v["id"], seen)
            if dup:
                flags[k].append(Flag(type="duplicate", severity="中",
                                     message=f"{dup} と同じ請求書です（取引先・請求番号・金額が一致）。",
                                     detail={"duplicate_of": dup, "match_on": ["vendor_id", "invoice_no", "total_incl_tax"]}))
                continue
            seen[k] = (v["id"], ex.invoice_no, ex.total_incl_tax)
            flags[k] += check_registration(master, ex)
            flags[k] += check_prices(master, v["id"], ex)
            if v.get("related_to_representative"):
                flags[k].append(Flag(type="related_party", severity="中",
                                     message=f"代表との取引です（{v['related_to_representative']}）。"))
        n = sum(1 for fs in flags.values() for f in fs if f.type in BLOCKING | {"duplicate"})
        return {"vendor_ids": vendor_ids, "flags": flags,
                "events": [f"[法務] 契約単価・振込先の口座・登録番号・二重送付を照合し、要確認{n}件"]}

    # ------------------------------------------------------------ 経理
    def accounting(state: State):
        journals = {}
        proc = state["processing_date"]
        for k, ex in state["extractions"].items():
            if any(f.type in BLOCKING | {"duplicate"} for f in state["flags"][k]):
                continue
            sm = _service_month(ex.period)
            lines: list[JournalLine] = []
            if R.rules()["company_rules"]["prepaid_when_service_month_is_after_invoice_processing_month"] \
                    and sm and sm > (proc.year, proc.month):
                lines.append(JournalLine(side="debit", account="前払費用", amount=ex.total_incl_tax,
                                         note=f"{ex.period}。消費税は役務提供月に計上する会社ルール"))
            else:
                chosen = creator.classify_lines(ex, accounts)
                groups: dict[tuple[str, int], int] = {}
                for line, acct in zip(ex.lines, chosen):
                    groups[(acct, line.tax_rate)] = groups.get((acct, line.tax_rate), 0) + line.amount
                tax_total = sum(t.tax for t in ex.tax_breakdown)
                if ex.registration_number:
                    deductible = tax_total
                else:  # 適格請求書でなければ経過措置の割合だけ控除し、残りは費用に含める
                    deductible = tax_total * R.transitional_ratio_percent(ex.issue_date) // 100
                first = True
                for (acct, rate), base in groups.items():
                    amount = base + (tax_total - deductible if first else 0)
                    first = False
                    lines.append(JournalLine(side="debit", account=acct, amount=amount,
                                             tax_category=f"課税仕入{rate}%" + ("（軽減）" if rate == 8 else "")))
                lines.append(JournalLine(side="debit", account="仮払消費税等", amount=deductible))
            lines.append(JournalLine(side="credit", account="未払金", amount=ex.total_incl_tax))
            assert sum(l.amount for l in lines if l.side == "debit") == sum(l.amount for l in lines if l.side == "credit")
            journals[k] = lines
        return {"journals": journals, "events": [f"[経理] 仕訳候補を{len(journals)}件作成（貸借一致を確認）"]}

    # ------------------------------------------------------------ 総務
    def general_affairs(state: State):
        actions: dict[str, list[Action]] = {k: [] for k in state["extractions"]}
        drafts = 0
        for k, ex in state["extractions"].items():
            flags = state["flags"][k]
            if any(f.type == "duplicate" for f in flags):
                actions[k].append(Action(type="record_duplicate", payload={"invoice_no": ex.invoice_no,
                                         "duplicate_of": next(f.detail["duplicate_of"] for f in flags if f.type == "duplicate")}))
                continue
            if any(f.type == "bank_account_mismatch" for f in flags):
                continue  # 送り主が本物かわからないので、返信の下書きは作らない。登録してある電話番号で確認する
            mismatch = [f for f in flags if f.type == "unit_price_mismatch"]
            if mismatch:
                issue = " ".join(f.message for f in mismatch)
                body = creator.draft_vendor_email(ex.vendor_name, master.company["name"], issue)
                actions[k].append(Action(type="draft_email", payload={"to": ex.vendor_name, "body": body}))
                drafts += 1
                continue
            if k in state["journals"]:
                journal_date = ex.issue_date
                sm = _service_month(ex.period)
                if sm and sm < (state["processing_date"].year, state["processing_date"].month):
                    # 前月以前の役務は、その月の末日付けで計上する（月次締めに間に合わせる）
                    journal_date = date(sm[0], sm[1], calendar.monthrange(*sm)[1])
                actions[k].append(Action(type="post_journal", payload={
                    "date": journal_date.isoformat(), "description": f"{ex.vendor_name} {ex.invoice_no} {ex.period or ''}".strip(),
                    "lines": [l.model_dump() for l in state["journals"][k]]}))
                if ex.due_date:
                    pay = R.previous_business_day(ex.due_date)
                    note = None if pay == ex.due_date else f"支払期限{ex.due_date.month}月{ex.due_date.day}日は金融機関の休業日のため前営業日"
                    actions[k].append(Action(type="schedule_payment", reversible=True, payload={
                        "date": pay.isoformat(), "amount": ex.total_incl_tax, "vendor": ex.vendor_name, "note": note,
                        # 請求書の記載ではなく、マスタに登録してある口座を使う
                        "account": registered_account(master.find_vendor(ex.vendor_name)).model_dump()}))
        return {"actions": actions, "events": [f"[総務] 支払予定を作成し、確認メールの下書き{drafts}件"]}

    # ------------------------------------------------------------ 計画のとりまとめ（司令塔）
    def assemble(state: State):
        sample_dir = Path(state["sample_dir"])
        items = []
        for f in map(Path, state["files"]):
            k = _key(f)
            flags = state["flags"][k]
            if any(x.type == "duplicate" for x in flags):
                decision, why = "skip", "二重送付のため登録しません。"
            elif any(x.type in BLOCKING for x in flags):
                decision, why = "hold", "契約や読み取り内容と食い違いがあるため、仕訳を登録せず保留します。"
            else:
                decision, why = "post", "契約・振込先・登録番号・金額に問題がないため、仕訳と支払予定を登録します。"
            items.append(PlanItem(invoice_key=k, file=f.name, vendor_id=state["vendor_ids"].get(k), decision=decision,
                                  extraction=state["extractions"][k], flags=flags,
                                  actions=state["actions"].get(k, []), rationale=why))
        files = [Path(p) for p in state["files"]] + master.source_files(sample_dir)
        fp = source_fingerprint(files)
        plan_id = f"S1-{state['processing_date'].isoformat()}-{fp[:8]}"
        plan = ExecutionPlan(plan_id=plan_id, scenario="scenario1", processing_date=state["processing_date"],
                             source_fingerprint=fp, items=items)
        return {"plan": plan, "events": [f"[司令塔] 実行計画 {plan_id} をまとめた（登録{sum(i.decision == 'post' for i in items)}件・"
                                         f"保留{sum(i.decision == 'hold' for i in items)}件・見送り{sum(i.decision == 'skip' for i in items)}件）"]}

    g = StateGraph(State)
    for name, fn in [("conductor", conductor), ("reader", reader), ("legal", legal), ("accounting", accounting),
                     ("general_affairs", general_affairs), ("assemble", assemble)]:
        g.add_node(name, fn)
    g.add_edge(START, "conductor")
    g.add_edge("conductor", "reader")
    g.add_edge("reader", "legal")
    g.add_edge("legal", "accounting")
    g.add_edge("accounting", "general_affairs")
    g.add_edge("general_affairs", "assemble")
    g.add_edge("assemble", END)
    return g.compile()


def create_plan(sample_dir: Path, processing_date: date, creator: LLM) -> ExecutionPlan:
    """作成エージェントの担当分。審査はまだ付いていない。"""
    graph = build_graph(MasterData.load(sample_dir), creator)
    out = graph.invoke({"sample_dir": str(sample_dir), "processing_date": processing_date, "events": []})
    return out["plan"].model_copy(update={"events": out["events"]})


def review_plan(sample_dir: Path, plan: ExecutionPlan, reviewer: LLM) -> ExecutionPlan:
    """審査エージェントの担当分。計画の中身は変えず、審査結果だけを付ける。

    AWSでは作成と別の Lambda・別の権限で動かし、作成側のモデルは呼べないようにする。
    """
    master = MasterData.load(sample_dir)
    vendors = {v["id"]: v for v in master.vendors}
    contracts = [dict(c, vendor_name=vendors[c["vendor_id"]]["name"],
                      registered_bank_account=registered_account(vendors[c["vendor_id"]]).model_dump())
                 for c in master.contracts]
    rules_text = json.dumps(R.rules()["company_rules"], ensure_ascii=False)
    findings: list[ReviewFinding] = []

    def find(key, severity, message):
        findings.append(ReviewFinding(invoice_key=key, severity=severity, message=message))

    earlier: list[dict] = []
    for item in plan.items:
        # 第1段階：作成エージェントの判断を見ずに、書類だけから見立てを出す
        pdf = (sample_dir / "scenario1" / "invoices" / item.file).read_bytes()
        view = reviewer.independent_check(pdf, item.file, contracts, earlier, rules_text)
        earlier.append({"invoice_no": view.invoice_no, "total_incl_tax": view.total_incl_tax})
        # 第2段階：見立てと計画をコードで突き合わせる
        if view.total_incl_tax != item.extraction.total_incl_tax:
            find(item.invoice_key, "高", f"合計額の読み取りが一致しません（審査{view.total_incl_tax:,}円）。")
        if view.expected_decision != item.decision:
            find(item.invoice_key, "高", f"扱いの判断が一致しません（審査は{view.expected_decision}）。" + " ".join(view.concerns))
        for a in item.actions:
            if a.type == "post_journal":
                lines = a.payload["lines"]
                if (sum(l["amount"] for l in lines if l["side"] == "debit")
                        != sum(l["amount"] for l in lines if l["side"] == "credit")):
                    find(item.invoice_key, "高", "仕訳の貸借が一致しません。")
            if a.type == "schedule_payment" and R.is_bank_closed(date.fromisoformat(a.payload["date"])):
                find(item.invoice_key, "高", "支払日が金融機関の休業日です。")
        if any(f.type == "related_party" for f in item.flags):
            find(item.invoice_key, "中", "代表との取引です。取引条件の妥当性を代表の判断として記録してください。")
    verdict = "異議あり" if any(f.severity == "高" for f in findings) else "一次確認済み"
    return plan.model_copy(update={
        "review": ReviewResult(verdict=verdict, findings=findings, reviewer_model=reviewer.model_id),
        "events": plan.events + [f"[審査] 書類から独立に見立てを出して計画と照合：{verdict}"]})


def run(sample_dir: Path, processing_date: date, creator: LLM, reviewer: LLM) -> ExecutionPlan:
    return review_plan(sample_dir, create_plan(sample_dir, processing_date, creator), reviewer)
