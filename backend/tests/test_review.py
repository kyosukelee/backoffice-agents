"""審査エージェントの独立性：作成エージェントが読み違えても、審査で止まること。"""
from datetime import date

from backoffice import scenario1
from backoffice.llm import make_llm
from backoffice.llm.offline import OfflineLLM

from conftest import SAMPLES


class MisreadingCreator(OfflineLLM):
    """INV-04 の単価を契約どおりの3,000円と読み違える作成エージェント。"""

    def extract_invoice(self, pdf_bytes, filename, vendor_names):
        ex = super().extract_invoice(pdf_bytes, filename, vendor_names)
        if filename.startswith("INV-04"):
            lines = [l.model_copy(update={"unit_price": 3000, "amount": 3000 * l.qty}) if l.unit_price == 3300 else l
                     for l in ex.lines]
            base = sum(l.amount for l in lines)
            ex = ex.model_copy(update={"lines": lines,
                                       "tax_breakdown": [ex.tax_breakdown[0].model_copy(update={"base": base, "tax": base // 10})],
                                       "total_incl_tax": base + base // 10})
        return ex


def test_reviewer_objects_when_creator_misreads():
    plan = scenario1.run(SAMPLES, date(2026, 12, 4), MisreadingCreator("creator"), make_llm("offline", "reviewer"))
    item = next(i for i in plan.items if i.invoice_key == "INV-04")
    assert item.decision == "post"                      # 作成エージェントは見逃した
    assert plan.review.verdict == "異議あり"             # 審査エージェントが止めた
    msgs = [f.message for f in plan.review.findings if f.invoice_key == "INV-04"]
    assert any("合計額" in m for m in msgs)
    assert any("扱いの判断" in m for m in msgs)
