"""Amazon Bedrock の Converse API でモデルを呼ぶ。

出力の形はツール（inputSchema）で固定し、自由文の解析に頼らない。
金額の計算や照合はコード側で行い、モデルには読み取りと判断だけを任せる。
"""
from __future__ import annotations

import json

import boto3

from ..schemas import IndependentView, InvoiceExtraction

_READER_SYSTEM = (
    "あなたは経理担当の書類読み取りエージェントです。添付の請求書PDFから項目を正確に抜き出し、"
    "record_invoice ツールで返してください。推測で値を埋めず、記載がない項目はnullにしてください。"
    "金額は円の整数で、カンマや記号を含めないでください。軽減税率の印（※など）がある明細は税率8、それ以外は10です。"
)
_CLASSIFY_SYSTEM = (
    "あなたは経理エージェントです。請求書の各明細に、指定された勘定科目の一覧から最も適切なものを1つずつ選び、"
    "classify_lines ツールで返してください。一覧にない科目は使わないでください。"
)
_EMAIL_SYSTEM = (
    "あなたは総務エージェントです。取引先に送る丁寧なビジネスメールの下書きを日本語で書いてください。"
    "件名から始め、相手を責めない表現で、事実と依頼事項だけを簡潔に書きます。署名は会社名だけにします。"
)
_REVIEW_SYSTEM = (
    "あなたは審査エージェントです。作成エージェントの判断は見せられていません。添付の請求書と、"
    "契約の単価表・これまでに受け取った請求書の一覧・社内ルールだけから、この請求書をどう扱うべきかを独立に判断し、"
    "independent_view ツールで返してください。decision は post（登録してよい）、hold（人の確認が必要）、"
    "skip（登録しない。二重送付など）のいずれかです。"
)


class BedrockLLM:
    def __init__(self, model_id: str, region: str, client=None):
        self.model_id = model_id
        self.client = client or boto3.client("bedrock-runtime", region_name=region)

    # ------------------------------------------------------------ 共通
    def _converse(self, system: str, content: list[dict], tool: dict | None = None, max_tokens: int = 4096):
        kwargs = dict(modelId=self.model_id, system=[{"text": system}],
                      messages=[{"role": "user", "content": content}],
                      inferenceConfig={"maxTokens": max_tokens, "temperature": 0})
        if tool:
            kwargs["toolConfig"] = {"tools": [{"toolSpec": tool}], "toolChoice": {"tool": {"name": tool["name"]}}}
        resp = self.client.converse(**kwargs)
        blocks = resp["output"]["message"]["content"]
        if tool:
            for b in blocks:
                if "toolUse" in b:
                    return b["toolUse"]["input"]
            raise RuntimeError("モデルがツールを呼びませんでした")
        return "".join(b.get("text", "") for b in blocks)

    @staticmethod
    def _pdf(pdf_bytes: bytes) -> dict:
        # name に使える文字は英数字・空白・ハイフン・括弧に限られるため、固定の名前にする
        return {"document": {"format": "pdf", "name": "invoice", "source": {"bytes": pdf_bytes}}}

    # ------------------------------------------------------------ 作成エージェント
    def extract_invoice(self, pdf_bytes, filename, vendor_names):
        tool = {"name": "record_invoice", "description": "請求書から読み取った項目を記録する",
                "inputSchema": {"json": InvoiceExtraction.model_json_schema()}}
        text = ("取引先マスタにある発行者名の候補：" + "、".join(vendor_names)
                + "\n発行者名は候補の表記に合わせてください。")
        data = self._converse(_READER_SYSTEM, [self._pdf(pdf_bytes), {"text": text}], tool)
        return InvoiceExtraction.model_validate(data)

    def classify_lines(self, ex, accounts):
        schema = {"type": "object", "properties": {"accounts": {
            "type": "array", "items": {"type": "object", "properties": {
                "line_index": {"type": "integer"}, "account": {"type": "string", "enum": accounts},
                "reason": {"type": "string"}}, "required": ["line_index", "account", "reason"]}}},
            "required": ["accounts"]}
        tool = {"name": "classify_lines", "description": "明細ごとの勘定科目を記録する", "inputSchema": {"json": schema}}
        lines = [{"line_index": i, "item": l.item, "amount": l.amount, "tax_rate": l.tax_rate}
                 for i, l in enumerate(ex.lines)]
        text = (f"取引先：{ex.vendor_name}\n対象：{ex.period}\n明細：{json.dumps(lines, ensure_ascii=False)}\n"
                f"使える勘定科目：{'、'.join(accounts)}")
        data = self._converse(_CLASSIFY_SYSTEM, [{"text": text}], tool)
        by_index = {a["line_index"]: a["account"] for a in data["accounts"]}
        return [by_index.get(i, "雑費") for i in range(len(ex.lines))]

    def draft_vendor_email(self, vendor_name, company_name, issue):
        text = f"宛先：{vendor_name}\n差出人：{company_name}\n伝えたいこと：{issue}\n依頼：内容の確認と、必要なら請求書の訂正"
        return self._converse(_EMAIL_SYSTEM, [{"text": text}], max_tokens=1024).strip()

    # ------------------------------------------------------------ 審査エージェント
    def independent_check(self, pdf_bytes, filename, contracts, earlier, rules_text):
        schema = {"type": "object", "properties": {
            "invoice_no": {"type": "string"}, "total_incl_tax": {"type": "integer"},
            "decision": {"type": "string", "enum": ["post", "hold", "skip"]},
            "concerns": {"type": "array", "items": {"type": "string"}}},
            "required": ["invoice_no", "total_incl_tax", "decision", "concerns"]}
        tool = {"name": "independent_view", "description": "請求書の扱いについての独立した見立てを記録する",
                "inputSchema": {"json": schema}}
        text = (f"契約の単価表：{json.dumps(contracts, ensure_ascii=False)}\n"
                f"これまでに受け取った請求書：{json.dumps(earlier, ensure_ascii=False)}\n"
                f"社内ルール：{rules_text}")
        data = self._converse(_REVIEW_SYSTEM, [self._pdf(pdf_bytes), {"text": text}], tool)
        return IndependentView(file=filename, invoice_no=data["invoice_no"], total_incl_tax=data["total_incl_tax"],
                               expected_decision=data["decision"], concerns=data["concerns"])
