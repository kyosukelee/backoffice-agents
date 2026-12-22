"""エージェントが使う読み取り専用のツール。

金額の照合や二重送付の判定のように答えが一つに決まるものは、モデルに任せずコードで判定する。
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .schemas import BankAccount, Flag, InvoiceExtraction


@dataclass
class MasterData:
    company: dict
    vendors: list[dict]
    contracts: list[dict]
    registry: list[dict]

    @classmethod
    def load(cls, sample_dir: Path, scenario_dir: str = "scenario1") -> "MasterData":
        def j(p):
            return json.loads((sample_dir / p).read_text(encoding="utf-8"))
        contracts_path = sample_dir / scenario_dir / "contracts.json"
        contracts = j(f"{scenario_dir}/contracts.json") if contracts_path.exists() else []
        return cls(company=j("master/company.json"), vendors=j("master/vendors.json"),
                   contracts=contracts, registry=j("master/invoice_registry_mock.json")["registered"])

    def source_files(self, sample_dir: Path, scenario_dir: str = "scenario1") -> list[Path]:
        files = [sample_dir / "master" / n for n in ("company.json", "vendors.json", "invoice_registry_mock.json")]
        if (sample_dir / scenario_dir / "contracts.json").exists():
            files.append(sample_dir / scenario_dir / "contracts.json")
        return files

    def vendor_names(self) -> list[str]:
        return [v["name"] for v in self.vendors]

    def find_vendor(self, name: str) -> dict | None:
        n = _norm(name)
        for v in self.vendors:
            if _norm(v["name"]) == n:
                return v
        return None


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def normalize_item(name: str) -> str:
    """請求書の品目名から、契約の品目名と比べられる形にする（軽減税率の印や対象月を外す）。"""
    s = name.replace("※", "").strip()
    s = re.sub(r"\s*\d{4}年\d{1,2}月(分|利用分)?$", "", s)
    return _norm(s)


def check_registration(master: MasterData, ex: InvoiceExtraction) -> list[Flag]:
    if not ex.registration_number:
        return [Flag(type="no_registration_number", severity="中",
                     message="登録番号の記載がありません。経過措置での処理になります。")]
    if not any(r["registration_number"] == ex.registration_number for r in master.registry):
        return [Flag(type="registration_not_found", severity="高",
                     message=f"登録番号 {ex.registration_number} が登録事業者リストに見つかりません。",
                     detail={"registration_number": ex.registration_number})]
    return []


_SMALL_KANA = str.maketrans("ァィゥェォッャュョヮ", "アイウエオツヤユヨワ")
_ACCOUNT_FIELDS = {"bank": "金融機関", "branch": "支店", "account_type": "預金の種類", "number": "口座番号", "holder": "口座名義"}


def _norm_account(field: str, value: str) -> str:
    """全角・半角、空白、小さいカナの違いだけを吸収する。それ以外の違いはすべて「違う」とみなす。"""
    s = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).translate(_SMALL_KANA)
    if field == "holder":
        # 「（カ」「（カ）」のような法人の略語は、書き方が請求書によって違い、AIが省いて読むこともある
        return re.sub(r"[()]", "", re.sub(r"\((カ|ユ|ド)\)?$|^(カ|ユ|ド)\)", "", s))
    return s.removesuffix("預金") if field == "account_type" else s


def registered_account(vendor: dict) -> BankAccount:
    """取引先マスタに登録してある振込先。支払いには必ずこちらを使う。"""
    bank, branch, kind, number, holder = vendor["bank"].split(maxsplit=4)
    return BankAccount(bank=bank, branch=branch, account_type=kind, number=number, holder=holder)


def check_bank_account(vendor: dict, ex: InvoiceExtraction) -> list[Flag]:
    """請求書の振込先が、登録してある口座と同じか（振込先のすり替えを見つける）。"""
    if ex.bank_account is None:
        return [Flag(type="no_bank_account", severity="中",
                     message="請求書に振込先の記載がありません。登録してある口座に支払います。")]
    want = registered_account(vendor)
    diff = [f for f in _ACCOUNT_FIELDS
            if _norm_account(f, getattr(ex.bank_account, f)) != _norm_account(f, getattr(want, f))]
    if not diff:
        return []
    pairs = "、".join(f"{_ACCOUNT_FIELDS[f]}：登録 {getattr(want, f)} → 請求書 {getattr(ex.bank_account, f)}" for f in diff)
    if diff == ["holder"]:
        # 振込先そのもの（金融機関・支店・種類・番号）は同じで、支払いには登録してある口座を使う。止めずに知らせる
        return [Flag(type="account_holder_differs", severity="中",
                     message=f"口座は登録どおりですが、名義の書き方が違います（{pairs}）。",
                     detail={"invoice": ex.bank_account.model_dump(), "registered": want.model_dump()})]
    return [Flag(type="bank_account_mismatch", severity="高",
                 message=(f"振込先が、登録してある口座と違います（{pairs}）。"
                          f"なりすましのおそれがあるため、請求書に書かれた連絡先ではなく、登録してある電話番号（{vendor['tel']}）に確認してください。"),
                 detail={"fields": diff, "invoice": ex.bank_account.model_dump(), "registered": want.model_dump(),
                         "tel": vendor["tel"]})]


def check_prices(master: MasterData, vendor_id: str, ex: InvoiceExtraction) -> list[Flag]:
    contract = next((c for c in master.contracts if c["vendor_id"] == vendor_id), None)
    if contract is None:
        return [Flag(type="no_contract", severity="中", message="照合できる契約がありません。")]
    prices = {_norm(p["item"]): p for p in contract["price_list"]}
    flags = []
    for line in ex.lines:
        p = prices.get(normalize_item(line.item))
        if p is None:
            flags.append(Flag(type="item_not_in_contract", severity="中",
                              message=f"「{line.item}」は契約の単価表にありません。",
                              detail={"item": line.item, "contract_id": contract["id"]}))
        elif p["unit_price"] != line.unit_price:
            diff = (line.unit_price - p["unit_price"]) * line.qty
            flags.append(Flag(
                type="unit_price_mismatch", severity="高",
                message=(f"「{line.item}」の単価が契約（{p['unit_price']:,}円）と違います（請求{line.unit_price:,}円）。"
                         f"差額は税抜{diff:,}円です。"),
                detail={"item": p["item"], "invoice_unit_price": line.unit_price,
                        "contract_unit_price": p["unit_price"], "contract_id": contract["id"], "qty": line.qty,
                        "difference_excl_tax": diff,
                        "difference_incl_tax": diff * (100 + line.tax_rate) // 100}))
    return flags


def check_arithmetic(ex: InvoiceExtraction) -> list[Flag]:
    """読み取った金額どうしが合っているか（読み取りの誤りを見つける）。"""
    flags = []
    by_rate: dict[int, int] = {}
    for l in ex.lines:
        if l.qty * l.unit_price != l.amount:
            flags.append(Flag(type="extraction_inconsistent", severity="高",
                              message=f"「{l.item}」の数量×単価と金額が合いません。"))
        by_rate[l.tax_rate] = by_rate.get(l.tax_rate, 0) + l.amount
    for t in ex.tax_breakdown:
        if by_rate.get(t.tax_rate) != t.base or t.base * t.tax_rate // 100 != t.tax:
            flags.append(Flag(type="extraction_inconsistent", severity="高",
                              message=f"{t.tax_rate}%対象の集計が明細と合いません。"))
    if sum(t.base + t.tax for t in ex.tax_breakdown) != ex.total_incl_tax:
        flags.append(Flag(type="extraction_inconsistent", severity="高", message="合計額が税率ごとの集計と合いません。"))
    return flags


def find_duplicate(ex: InvoiceExtraction, vendor_id: str | None,
                   seen: dict[str, tuple[str | None, str, int]]) -> str | None:
    """同じ取引先・請求番号・金額の請求書がすでにあれば、そのキーを返す。"""
    for key, (vid, no, total) in seen.items():
        if vid == vendor_id and no == ex.invoice_no and total == ex.total_incl_tax:
            return key
    return None
