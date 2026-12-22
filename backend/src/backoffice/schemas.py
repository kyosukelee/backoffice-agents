"""エージェント間で受け渡すデータの型。

実行計画（ExecutionPlan）が、代表の承認と実行係の実行の単位になる。
"""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

TaxRate = Literal[8, 10]
Severity = Literal["高", "中", "低"]


class LineItem(BaseModel):
    item: str = Field(description="品目名（請求書の記載どおり）")
    qty: int = Field(description="数量")
    unit: str = Field(description="単位")
    unit_price: int = Field(description="税抜の単価（円）")
    amount: int = Field(description="税抜の金額（円）")
    tax_rate: TaxRate = Field(description="適用税率。軽減税率の印があれば8、なければ10")


class TaxBreakdown(BaseModel):
    tax_rate: TaxRate
    base: int = Field(description="その税率の対象額（税抜）")
    tax: int = Field(description="その税率の消費税額")


class BankAccount(BaseModel):
    bank: str = Field(description="金融機関名")
    branch: str = Field(description="支店名")
    account_type: str = Field(description="預金の種類（普通・当座など）")
    number: str = Field(description="口座番号。先頭の0も含めて記載どおり")
    holder: str = Field(description="口座名義。「（カ」などの法人の略語も省かず、小さいカナも直さず、記載どおり")


class InvoiceExtraction(BaseModel):
    """書類読み取りエージェントの出力。"""

    vendor_name: str = Field(description="請求書の発行者名")
    invoice_no: str = Field(description="請求番号")
    issue_date: date = Field(description="発行日")
    due_date: date | None = Field(default=None, description="支払期限。記載がなければnull")
    period: str | None = Field(default=None, description="対象期間（例：2026年11月分）")
    registration_number: str | None = Field(default=None, description="適格請求書発行事業者の登録番号。記載がなければnull")
    bank_account: BankAccount | None = Field(default=None, description="お振込先の口座。記載がなければnull")
    lines: list[LineItem]
    tax_breakdown: list[TaxBreakdown]
    total_incl_tax: int = Field(description="税込の合計額")


class Flag(BaseModel):
    """人の判断が必要な点。"""

    type: str
    severity: Severity = "中"
    message: str
    detail: dict = Field(default_factory=dict)


class JournalLine(BaseModel):
    side: Literal["debit", "credit"]
    account: str
    amount: int
    tax_category: str | None = None
    note: str | None = None


class Action(BaseModel):
    """実行係が行う操作。エージェントはこれを作るだけで、実行はしない。"""

    type: Literal["post_journal", "schedule_payment", "draft_email", "record_duplicate"]
    payload: dict
    reversible: bool = True


class PlanItem(BaseModel):
    invoice_key: str
    file: str
    vendor_id: str | None
    decision: Literal["post", "hold", "skip"]
    extraction: InvoiceExtraction
    flags: list[Flag] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)
    rationale: str


class IndependentView(BaseModel):
    """審査エージェントが、作成エージェントの判断を見ずに書類とルールだけから出す見立て。"""

    file: str
    invoice_no: str
    total_incl_tax: int
    expected_decision: Literal["post", "hold", "skip"]
    concerns: list[str] = Field(default_factory=list)


class ReviewFinding(BaseModel):
    invoice_key: str | None
    severity: Severity
    message: str


class ReviewResult(BaseModel):
    verdict: Literal["一次確認済み", "異議あり"]
    findings: list[ReviewFinding] = Field(default_factory=list)
    reviewer_model: str


class ExecutionPlan(BaseModel):
    plan_id: str
    scenario: str
    processing_date: date
    source_fingerprint: str = Field(description="計画を作ったときの元データのハッシュ")
    items: list[PlanItem]
    events: list[str] = Field(default_factory=list, description="エージェントの動きの記録（画面表示用）")
    review: ReviewResult | None = None


class Approval(BaseModel):
    plan_id: str
    plan_hash: str
    approved_by: str
    approved_at: str
