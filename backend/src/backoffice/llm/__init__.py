"""モデル呼び出しの差し替え口。

- BedrockLLM：Amazon Bedrock の Converse API を使う本番用
- OfflineLLM：AWSなしでテストを回すための代役（決まった処理で同じ形の出力を返す）
"""
from __future__ import annotations

from typing import Protocol

from ..schemas import IndependentView, InvoiceExtraction


class LLM(Protocol):
    model_id: str

    def extract_invoice(self, pdf_bytes: bytes, filename: str, vendor_names: list[str]) -> InvoiceExtraction: ...

    def classify_lines(self, ex: InvoiceExtraction, accounts: list[str]) -> list[str]: ...

    def draft_vendor_email(self, vendor_name: str, company_name: str, issue: str) -> str: ...

    def independent_check(self, pdf_bytes: bytes, filename: str, contracts: list[dict],
                          earlier: list[dict], rules_text: str) -> IndependentView: ...


def make_llm(kind: str, role: str) -> LLM:
    """kind は offline か bedrock。role は creator（作成）か reviewer（審査）。"""
    if kind == "offline":
        from .offline import OfflineLLM
        return OfflineLLM(role)
    if kind == "bedrock":
        from .bedrock import BedrockLLM
        from ..config import settings
        s = settings()
        return BedrockLLM(s.creator_model_id if role == "creator" else s.reviewer_model_id, s.region)
    raise ValueError(f"unknown llm kind: {kind}")
