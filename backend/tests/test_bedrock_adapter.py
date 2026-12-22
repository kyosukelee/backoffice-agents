"""Bedrock への呼び出しの形を、実際のAWSを使わずに確かめる。"""
from datetime import date

import pytest

from backoffice.llm.bedrock import BedrockLLM, ModelOutputError
from backoffice.schemas import InvoiceExtraction


class FakeClient:
    def __init__(self, tool_input=None, text=None):
        self.tool_input, self.text, self.calls = tool_input, text, []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self.tool_input is not None:
            content = [{"toolUse": {"toolUseId": "t1", "name": "x", "input": self.tool_input}}]
        else:
            content = [{"text": self.text}]
        return {"output": {"message": {"role": "assistant", "content": content}}}


SAMPLE = {
    "vendor_name": "サンプル通信株式会社", "invoice_no": "DT-26110587", "issue_date": "2026-12-01",
    "due_date": "2026-12-28", "period": "2026年11月利用分", "registration_number": "T7100000000004",
    "lines": [{"item": "光回線", "qty": 1, "unit": "月", "unit_price": 5000, "amount": 5000, "tax_rate": 10}],
    "tax_breakdown": [{"tax_rate": 10, "base": 5000, "tax": 500}], "total_incl_tax": 5500,
}


def test_extract_invoice_sends_pdf_and_tool():
    client = FakeClient(tool_input=SAMPLE)
    llm = BedrockLLM("au.anthropic.claude-haiku-4-5-20251001-v1:0", "ap-southeast-2", client=client)
    ex = llm.extract_invoice(b"%PDF-1.4 dummy", "INV-03.pdf", ["サンプル通信株式会社"])
    assert isinstance(ex, InvoiceExtraction) and ex.issue_date == date(2026, 12, 1)
    call = client.calls[0]
    assert call["modelId"] == "au.anthropic.claude-haiku-4-5-20251001-v1:0"
    doc = call["messages"][0]["content"][0]["document"]
    assert doc["format"] == "pdf" and doc["name"] == "invoice" and doc["source"]["bytes"].startswith(b"%PDF")
    assert call["toolConfig"]["tools"][0]["toolSpec"]["name"] == "record_invoice"
    # Claude 5.5 世代で400エラーになる指定を送っていないこと
    assert "toolChoice" not in call["toolConfig"]
    assert set(call["inferenceConfig"]) == {"maxTokens"}


class SequenceClient(FakeClient):
    def __init__(self, *contents):
        super().__init__()
        self.contents = list(contents)

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return {"output": {"message": {"role": "assistant", "content": self.contents.pop(0)}}}


THINKING = {"reasoningContent": {"reasoningText": {"text": "考え中"}}}


def test_retries_once_when_tool_is_not_called():
    client = SequenceClient([THINKING, {"text": "読み取りました"}], [THINKING, {"toolUse": {"input": SAMPLE}}])
    llm = BedrockLLM("m", "ap-southeast-2", client=client)
    assert llm.extract_invoice(b"%PDF", "a.pdf", []).total_incl_tax == 5500
    assert "ツールが呼ばれていません" in str(client.calls[1]["messages"])


def test_gives_up_after_second_bad_output():
    bad = [{"toolUse": {"input": {**SAMPLE, "total_incl_tax": "不明"}}}]
    llm = BedrockLLM("m", "ap-southeast-2", client=SequenceClient(bad, bad))
    with pytest.raises(ModelOutputError):
        llm.extract_invoice(b"%PDF", "a.pdf", [])


def test_classify_lines_restricts_to_chart_of_accounts():
    client = FakeClient(tool_input={"accounts": [{"line_index": 0, "account": "通信費", "reason": "回線の利用料"}]})
    llm = BedrockLLM("au.anthropic.claude-haiku-4-5-20251001-v1:0", "ap-southeast-2", client=client)
    out = llm.classify_lines(InvoiceExtraction.model_validate(SAMPLE), ["通信費", "消耗品費"])
    assert out == ["通信費"]
    schema = client.calls[0]["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert schema["properties"]["accounts"]["items"]["properties"]["account"]["enum"] == ["通信費", "消耗品費"]


def test_independent_check_uses_reviewer_model_without_creator_output():
    client = FakeClient(tool_input={"invoice_no": "DT-26110587", "total_incl_tax": 5500, "decision": "post", "concerns": []})
    llm = BedrockLLM("au.anthropic.claude-sonnet-4-6", "ap-southeast-2", client=client)
    view = llm.independent_check(b"%PDF-1.4", "INV-03.pdf", contracts=[], earlier=[], rules_text="{}")
    assert view.expected_decision == "post"
    sent = str(client.calls[0]["messages"])
    assert "仕訳" not in sent and "rationale" not in sent   # 作成エージェントの判断は渡さない
