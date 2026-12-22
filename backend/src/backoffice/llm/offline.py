"""AWSなしでテストを回すための代役。

PDFの文字と表を決まった手順で読み取り、モデルと同じ形の出力を返す。
本番のモデルの賢さを再現するものではなく、グラフ・計画・実行係の動きを検証するためのもの。
"""
from __future__ import annotations

import io
import re
from datetime import date

import pdfplumber

from ..schemas import BankAccount, IndependentView, InvoiceExtraction, LineItem, TaxBreakdown
from ..tools import check_bank_account, normalize_item

_ACCOUNT_KEYWORDS = [
    ("お茶", "会議費"), ("コピー用紙", "消耗品費"), ("トナー", "消耗品費"),
    ("賃料", "地代家賃"), ("共益費", "地代家賃"), ("回線", "通信費"), ("サーバー", "通信費"),
    ("ストレージ", "通信費"), ("デザイン", "外注費"), ("原稿", "外注費"), ("保守", "外注費"), ("編集", "外注費"),
]


def _num(s: str) -> int:
    return int(s.replace(",", "").replace("¥", "").strip())


def _date(m) -> date:
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def parse_invoice_pdf(pdf_bytes: bytes, vendor_names: list[str]) -> InvoiceExtraction:
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        page = pdf.pages[0]
        text = page.extract_text() or ""
        tables = page.extract_tables()

    def find(pattern):
        return re.search(pattern, text)

    vendor = next((n for n in vendor_names if n in text.split("御中", 1)[-1]), "")
    lines = []
    for row in (tables[0][1:] if tables else []):
        item, qty, unit, price, amount = row
        lines.append(LineItem(item=item, qty=_num(qty), unit=unit, unit_price=_num(price),
                              amount=_num(amount), tax_rate=8 if "※" in item else 10))
    breakdown = [TaxBreakdown(tax_rate=int(m.group(1)), base=_num(m.group(2)), tax=_num(m.group(3)))
                 for m in re.finditer(r"(\d+)%対象.*?税抜 ([\d,]+) 消費税(?:相当額)? ([\d,]+)", text)]
    due = find(r"お支払期限：(\d{4})年(\d{1,2})月(\d{1,2})日")
    reg = find(r"登録番号：(T\d{13})")
    acct = find(r"お振込先\s*\n(\S+) (\S+) (\S+) (\d+) (.+)")
    period = find(r"対象：(.+)")
    return InvoiceExtraction(
        vendor_name=vendor,
        invoice_no=find(r"請求番号：(\S+)").group(1),
        issue_date=_date(find(r"発行日：(\d{4})年(\d{1,2})月(\d{1,2})日")),
        due_date=_date(due) if due else None,
        period=period.group(1).strip() if period else None,
        registration_number=reg.group(1) if reg else None,
        bank_account=BankAccount(bank=acct.group(1), branch=acct.group(2), account_type=acct.group(3),
                                 number=acct.group(4), holder=acct.group(5).strip()) if acct else None,
        lines=lines,
        tax_breakdown=breakdown,
        total_incl_tax=_num(find(r"合計（税込） ¥([\d,]+)").group(1)),
    )


class OfflineLLM:
    def __init__(self, role: str):
        self.model_id = f"offline-{role}"

    def extract_invoice(self, pdf_bytes, filename, vendor_names):
        return parse_invoice_pdf(pdf_bytes, vendor_names)

    def classify_lines(self, ex, accounts):
        out = []
        for l in ex.lines:
            acct = next((a for k, a in _ACCOUNT_KEYWORDS if k in l.item), "雑費")
            out.append(acct if acct in accounts else "雑費")
        return out

    def draft_vendor_email(self, vendor_name, company_name, issue):
        return (f"件名：ご請求内容のご確認のお願い\n\n{vendor_name}\nご担当者様\n\n"
                f"いつもお世話になっております。{company_name}です。\n"
                f"ご送付いただいた請求書について、{issue}\n"
                "契約書の単価表と照らし合わせたところ相違がございましたので、ご確認のうえ、"
                "必要であれば訂正した請求書をお送りいただけますでしょうか。\n\n"
                f"ご対応のほど、何卒よろしくお願いいたします。\n\n{company_name}")

    def independent_check(self, pdf_bytes, filename, contracts, earlier, rules_text):
        """作成エージェントの判断を見ずに、書類と契約だけから見立てを出す。"""
        names = sorted({c["vendor_name"] for c in contracts if c.get("vendor_name")})
        ex = parse_invoice_pdf(pdf_bytes, names or [""])
        concerns, decision = [], "post"
        if any(e["invoice_no"] == ex.invoice_no and e["total_incl_tax"] == ex.total_incl_tax for e in earlier):
            concerns.append("同じ請求番号・金額の請求書がすでにあります")
            decision = "skip"
        contract = next((c for c in contracts if c.get("vendor_name") == ex.vendor_name), None)
        if contract and decision == "post":
            prices = {normalize_item(p["item"]): p["unit_price"] for p in contract["price_list"]}
            for l in ex.lines:
                cp = prices.get(normalize_item(l.item))
                if cp is not None and cp != l.unit_price:
                    concerns.append(f"{l.item}の単価が契約と違います")
                    decision = "hold"
            reg = contract["registered_bank_account"]
            if any(f.type == "bank_account_mismatch" for f in check_bank_account({"bank": " ".join(reg.values()), "tel": ""}, ex)):
                concerns.append("振込先が登録してある口座と違います")
                decision = "hold"
        return IndependentView(file=filename, invoice_no=ex.invoice_no, total_incl_tax=ex.total_incl_tax,
                               expected_decision=decision, concerns=concerns)
