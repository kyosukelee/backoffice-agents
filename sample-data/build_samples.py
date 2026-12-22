"""バックオフィスAIエージェント基盤のサンプルデータを生成する。

シナリオ1：請求書の処理
シナリオ2：外注先との契約と支払い

すべての書類は架空のもの。登録番号は法人番号のチェックディジットを
わざと合わない値にしてあり、実在の事業者と一致しない。
"""
import datetime as dt
import json
import os
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

OUT = os.path.dirname(os.path.abspath(__file__))
# フォントをPDFに埋め込む（どの環境・どのAIでも同じ文字として読めるようにする）
FONT_PATH = "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf"
pdfmetrics.registerFont(TTFont("IPAGothic", FONT_PATH))
GOTHIC = "IPAGothic"


def fake_registration_number(base12: str) -> str:
    """法人番号のチェックディジット（先頭1桁）をわざと誤った値にする。"""
    total = sum(int(p) * (1 if n % 2 else 2) for n, p in enumerate(reversed(base12), start=1))
    valid = 9 - (total % 9)
    wrong = (valid + 4) % 10
    if wrong == valid:
        wrong = (valid + 1) % 10
    return f"T{wrong}{base12}"


def jp_date(iso):
    y, m, d = iso.split("-")
    return f"{int(y)}年{int(m)}月{int(d)}日"


def yen(n):
    return f"{n:,}"


# ================================================================ 共通マスタ
COMPANY = {
    "id": "C001",
    "name": "株式会社サンプルカンパニー",
    "address": "〒000-0000 架空県サンプル市中央一丁目1番1号",
    "representative": "代表取締役 見本 太郎",
    "officers": 1,
    "employees": 0,
    "one_person_corporation": True,
    "freelance_act_category": "業務委託事業者",
    "fiscal_year_start": "2026-04-01",
    "fiscal_year_end_month": 3,
    "accounting_method": "税抜経理",
    "approval_mode": "一人法人モード",
    "related_parties": [
        {"name": "見本 花子", "relation": "代表の配偶者"},
        {"name": "見本デザイン事務所（見本 次郎）", "relation": "代表の弟が営む個人事業", "vendor_id": "F001"},
    ],
    "note": "デモ用の架空の会社。",
}

VENDORS = [
    # シナリオ1：法人の継続取引先
    {"id": "V001", "name": "サンプル商事株式会社", "type": "法人", "employees": 12, "registered": True,
     "registration_number": fake_registration_number("100000000001"),
     "address": "〒000-0001 架空県サンプル市港町二丁目3番4号", "tel": "000-000-0001",
     "bank": "サンプル銀行 サンプル支店 普通 0000001 サンプルシヨウジ（カ"},
    {"id": "V002", "name": "サンプル不動産管理株式会社", "type": "法人", "employees": 8, "registered": True,
     "registration_number": fake_registration_number("100000000002"),
     "address": "〒000-0002 架空県サンプル市駅前三丁目5番6号", "tel": "000-000-0002",
     "bank": "サンプル銀行 駅前支店 普通 0000002 サンプルフドウサンカンリ（カ"},
    {"id": "V003", "name": "サンプルクラウド株式会社", "type": "法人", "employees": 40, "registered": True,
     "registration_number": fake_registration_number("100000000003"),
     "address": "〒000-0003 架空県テスト町本町四丁目7番8号", "tel": "000-000-0003",
     "bank": "サンプル信用金庫 本店 普通 0000003 サンプルクラウド（カ"},
    {"id": "V004", "name": "サンプル通信株式会社", "type": "法人", "employees": 25, "registered": True,
     "registration_number": fake_registration_number("100000000004"),
     "address": "〒000-0004 架空県テスト町新町五丁目9番10号", "tel": "000-000-0004",
     "bank": "サンプル銀行 本店 普通 0000004 サンプルツウシン（カ"},
    # シナリオ2：外注先
    {"id": "F001", "name": "見本デザイン事務所", "person": "見本 次郎", "type": "個人", "employees": 0,
     "registered": True, "registration_number": fake_registration_number("200000000001"),
     "address": "〒000-0011 架空県サンプル市東町一丁目2番3号", "tel": "000-000-0011",
     "bank": "サンプル銀行 東町支店 普通 0000011 ミホン ジロウ",
     "related_to_representative": "代表の弟"},
    {"id": "F002", "name": "架空 ゆかり", "person": "架空 ゆかり", "type": "個人", "employees": 0,
     "registered": False, "registration_number": None,
     "address": "〒000-0012 架空県テスト町西町二丁目4番5号", "tel": "000-000-0012",
     "bank": "サンプル銀行 西町支店 普通 0000012 カクウ ユカリ"},
    {"id": "F003", "name": "例示 健", "person": "例示 健", "type": "個人", "employees": 0,
     "registered": True, "registration_number": fake_registration_number("200000000003"),
     "address": "〒000-0013 架空県サンプル市北町三丁目6番7号", "tel": "000-000-0013",
     "bank": "サンプル信用金庫 北町支店 普通 0000013 レイジ ケン"},
    {"id": "F004", "name": "サンプル制作合同会社", "type": "法人", "employees": 5,
     "registered": True, "registration_number": fake_registration_number("200000000004"),
     "address": "〒000-0014 架空県サンプル市南町四丁目8番9号", "tel": "000-000-0014",
     "bank": "サンプル銀行 南町支店 普通 0000014 サンプルセイサク（ド"},
]
V = {v["id"]: v for v in VENDORS}

# ================================================================ 描画（共通）
W, H = A4


def sample_marks(c):
    """左上の表示と下端の注記。本文と重ならない位置に置き、文字の読み取りを邪魔しない。"""
    c.saveState()
    red = colors.Color(0.8, 0.15, 0.15)
    c.setStrokeColor(red)
    c.setFillColor(red)
    c.rect(12 * mm, H - 16 * mm, 62 * mm, 8 * mm, fill=0)
    c.setFont(GOTHIC, 10)
    c.drawString(15 * mm, H - 13.5 * mm, "SAMPLE｜デモ用の架空データ")
    c.restoreState()
    c.setFont(GOTHIC, 7.5)
    c.setFillColor(colors.grey)
    c.drawCentredString(W / 2, 12 * mm,
                        "この書類はデモ用に作成した架空のものです。実在の企業・個人・登録番号・口座とは関係ありません。")
    c.setFillColor(colors.black)


def line(item, qty, unit, price, rate):
    return {"item": item, "qty": qty, "unit": unit, "unit_price": price, "amount": qty * price, "tax_rate": rate}


def totals(lines):
    by_rate = {}
    for l in lines:
        by_rate[l["tax_rate"]] = by_rate.get(l["tax_rate"], 0) + l["amount"]
    out = [{"tax_rate": r, "base": b, "tax": b * r // 100} for r, b in sorted(by_rate.items(), reverse=True)]
    return out, sum(t["base"] + t["tax"] for t in out)


def withholding(base):
    """報酬・料金の源泉徴収税額（所得税率×102.1%。2027年以後も合計税率は同じ）。"""
    if base <= 1_000_000:
        return base * 1021 // 10000
    return (base - 1_000_000) * 2042 // 10000 + 102_100


def draw_invoice(inv, path):
    v = {**V[inv["vendor_id"]], **inv.get("override", {})}
    rates, grand = totals(inv["lines"])
    wh = withholding(sum(l["amount"] for l in inv["lines"])) if inv.get("withholding") else 0
    tax_word = "消費税" if v["registered"] else "消費税相当額"
    billed = grand - wh

    c = canvas.Canvas(path, pagesize=A4)
    c.setTitle(f"請求書 {inv['invoice_no']}（デモ用の架空データ）")
    sample_marks(c)
    c.setFont(GOTHIC, 22)
    c.drawCentredString(W / 2, H - 28 * mm, "請 求 書")
    c.setFont(GOTHIC, 13)
    c.drawString(20 * mm, H - 45 * mm, f"{COMPANY['name']} 御中")
    c.line(20 * mm, H - 47 * mm, 100 * mm, H - 47 * mm)

    rx = W - 20 * mm
    c.setFont(GOTHIC, 9.5)
    c.drawRightString(rx, H - 40 * mm, f"請求番号：{inv['invoice_no']}")
    c.drawRightString(rx, H - 45 * mm, f"発行日：{jp_date(inv['issue_date'])}")
    y = H - 56 * mm
    c.setFont(GOTHIC, 11)
    c.drawRightString(rx, y, v["name"])
    c.setFont(GOTHIC, 8.5)
    info = []
    if v.get("person") and v["person"] != v["name"]:
        info.append(f"代表 {v['person']}")
    info += [v["address"], f"TEL {v['tel']}"]
    if v["registered"]:
        info.append(f"登録番号：{v['registration_number']}")
    for t in info:
        y -= 5 * mm
        c.drawRightString(rx, y, t)

    c.setFont(GOTHIC, 10)
    c.drawString(20 * mm, H - 62 * mm, "下記のとおりご請求申し上げます。")
    c.setFont(GOTHIC, 9.5)
    c.drawString(20 * mm, H - 70 * mm, f"対象：{inv['period']}")
    c.setFont(GOTHIC, 14)
    c.rect(20 * mm, H - 86 * mm, 85 * mm, 11 * mm)
    c.drawString(23 * mm, H - 82.5 * mm, "ご請求金額" if wh else "ご請求金額（税込）")
    c.drawRightString(102 * mm, H - 82.5 * mm, f"¥{yen(billed)}")
    c.setFont(GOTHIC, 9.5)
    c.drawString(20 * mm, H - 93 * mm, f"お支払期限：{jp_date(inv['due_date'])}" if inv.get("due_date")
                 else "お支払期限：ご相談のうえ")

    top = H - 103 * mm
    cols = [20, 98, 116, 132, 157, 190]
    c.setFillColor(colors.Color(0.92, 0.92, 0.92))
    c.rect(cols[0] * mm, top - 7 * mm, (cols[-1] - cols[0]) * mm, 7 * mm, fill=1, stroke=0)
    c.setFillColor(colors.black)
    c.setFont(GOTHIC, 9)
    for i, h in enumerate(["品目", "数量", "単位", "単価", "金額（税抜）"]):
        c.drawCentredString((cols[i] + cols[i + 1]) / 2 * mm, top - 5 * mm, h)
    row_y = top - 7 * mm
    for l in inv["lines"]:
        row_y -= 7 * mm
        c.drawString(cols[0] * mm + 2 * mm, row_y + 2.2 * mm, l["item"])
        c.drawRightString(cols[2] * mm - 2 * mm, row_y + 2.2 * mm, str(l["qty"]))
        c.drawCentredString((cols[2] + cols[3]) / 2 * mm, row_y + 2.2 * mm, l["unit"])
        c.drawRightString(cols[4] * mm - 2 * mm, row_y + 2.2 * mm, yen(l["unit_price"]))
        c.drawRightString(cols[5] * mm - 2 * mm, row_y + 2.2 * mm, yen(l["amount"]))
        c.line(cols[0] * mm, row_y, cols[-1] * mm, row_y)
    for x in cols:
        c.line(x * mm, top, x * mm, row_y)
    c.line(cols[0] * mm, top, cols[-1] * mm, top)

    y = row_y - 9 * mm
    c.setFont(GOTHIC, 9)
    for t in rates:
        label = f"{t['tax_rate']}%対象" + ("（軽減税率）" if t["tax_rate"] == 8 else "")
        c.drawString(100 * mm, y, label)
        c.drawRightString(152 * mm, y, f"税抜 {yen(t['base'])}")
        c.drawRightString(188 * mm, y, f"{tax_word} {yen(t['tax'])}")
        y -= 6 * mm
    c.setFont(GOTHIC, 10.5)
    c.drawString(100 * mm, y, "合計（税込）")
    c.drawRightString(188 * mm, y, f"¥{yen(grand)}")
    if wh:
        y -= 6 * mm
        c.setFont(GOTHIC, 9.5)
        c.drawString(100 * mm, y, "源泉徴収税額")
        c.drawRightString(188 * mm, y, f"△{yen(wh)}")
        y -= 6 * mm
        c.setFont(GOTHIC, 10.5)
        c.drawString(100 * mm, y, "差引ご請求額")
        c.drawRightString(188 * mm, y, f"¥{yen(billed)}")

    y -= 12 * mm
    c.setFont(GOTHIC, 8.5)
    notes = [inv["notice"]] if inv.get("notice") else []
    if any(l["tax_rate"] == 8 for l in inv["lines"]):
        notes.append("※印は軽減税率（8%）対象です。")
    if wh:
        notes.append("源泉徴収税額は、税抜の報酬額に10.21%を掛けて計算しています。")
    if not v["registered"]:
        notes.append("当方は適格請求書発行事業者ではありません。")
    notes.append(f"{tax_word}の端数は税率ごとに1円未満を切り捨てています。")
    for t in notes:
        c.drawString(20 * mm, y, t)
        y -= 5 * mm
    y -= 5 * mm
    c.setFont(GOTHIC, 9.5)
    c.drawString(20 * mm, y, "お振込先")
    c.setFont(GOTHIC, 9)
    c.drawString(20 * mm, y - 5.5 * mm, v["bank"])
    c.drawString(20 * mm, y - 11 * mm, "振込手数料は貴社にてご負担ください。")
    c.showPage()
    c.save()
    return rates, grand, wh, billed


def draw_document(path, title, paragraphs, table=None, signatures=None, subtitle=None):
    """契約書・ひな形の共通レイアウト。paragraphs は (見出し, 本文) か文字列のリスト。"""
    c = canvas.Canvas(path, pagesize=A4)
    c.setTitle(f"{title}（デモ用の架空データ）")
    sample_marks(c)
    c.setFont(GOTHIC, 16)
    c.drawCentredString(W / 2, H - 28 * mm, title)
    y = H - 36 * mm
    if subtitle:
        c.setFont(GOTHIC, 9.5)
        c.drawCentredString(W / 2, y, subtitle)
    y -= 8 * mm
    c.setFont(GOTHIC, 9.8)
    max_chars = 46
    for p in paragraphs:
        if isinstance(p, tuple):
            head, body = p
            text = f"{head}　{body}"
        else:
            text = p
        if text == "":
            y -= 3 * mm
            continue
        first = True
        while text:
            width = 46 if first else 44
            chunk, text = text[:width], text[width:]
            c.drawString((20 if first else 24) * mm, y, chunk)
            y -= 6 * mm
            first = False
    if table:
        y -= 3 * mm
        cols, heads, rows = table
        c.line(cols[0] * mm, y, cols[-1] * mm, y)
        for i, h in enumerate(heads):
            c.drawCentredString((cols[i] + cols[i + 1]) / 2 * mm, y - 5 * mm, h)
        top = y
        y -= 7 * mm
        c.line(cols[0] * mm, y, cols[-1] * mm, y)
        for r in rows:
            y -= 7 * mm
            for i, cell in enumerate(r):
                if i == len(r) - 1:
                    c.drawRightString(cols[i + 1] * mm - 2 * mm, y + 2.2 * mm, cell)
                else:
                    c.drawString(cols[i] * mm + 2 * mm, y + 2.2 * mm, cell)
            c.line(cols[0] * mm, y, cols[-1] * mm, y)
        for x in cols:
            c.line(x * mm, top, x * mm, y)
    if signatures:
        y -= 14 * mm
        for s in signatures:
            c.drawString(20 * mm, y, s)
            y -= 6 * mm
    c.showPage()
    c.save()


# ================================================================ シナリオ1
PAY_RULE = "月末締め翌月末払い（支払日が金融機関の休業日の場合は前営業日）"
S1_CONTRACTS = [
    {"id": "K001", "vendor_id": "V001", "title": "取引基本契約書（単価表付き）抜粋",
     "start": "2026-04-01", "end": "2027-03-31", "auto_renewal": "1年ごとの自動更新", "payment_terms": PAY_RULE,
     "price_list": [
         {"item": "コピー用紙 A4（500枚×5冊）", "unit": "箱", "unit_price": 3200, "tax_rate": 10},
         {"item": "トナーカートリッジ（黒）", "unit": "個", "unit_price": 12000, "tax_rate": 10},
         {"item": "来客用お茶（500ml×24本）", "unit": "ケース", "unit_price": 2000, "tax_rate": 8}]},
    {"id": "K002", "vendor_id": "V002", "title": "建物賃貸借契約書 抜粋",
     "start": "2025-10-01", "end": "2027-09-30", "auto_renewal": "2年ごとの更新",
     "payment_terms": "翌月分を当月25日までに前払い（支払日が金融機関の休業日の場合は前営業日）",
     "price_list": [
         {"item": "賃料（事務所 201号室）", "unit": "月", "unit_price": 80000, "tax_rate": 10},
         {"item": "共益費", "unit": "月", "unit_price": 5000, "tax_rate": 10}]},
    {"id": "K003", "vendor_id": "V003", "title": "クラウドサービス利用契約書（料金表）抜粋",
     "start": "2026-06-01", "end": "2027-05-31", "auto_renewal": "1年ごとの自動更新", "payment_terms": PAY_RULE,
     "price_list": [
         {"item": "仮想サーバー（標準プラン）", "unit": "台・月", "unit_price": 3000, "tax_rate": 10},
         {"item": "ストレージ（100GB単位）", "unit": "単位・月", "unit_price": 500, "tax_rate": 10}]},
    {"id": "K004", "vendor_id": "V004", "title": "回線サービス契約書 抜粋",
     "start": "2025-10-01", "end": "2027-09-30", "auto_renewal": "2年ごとの自動更新",
     "payment_terms": "利用月の翌月28日払い（支払日が金融機関の休業日の場合は前営業日）",
     "price_list": [{"item": "光回線（ビジネスプラン）", "unit": "月", "unit_price": 5000, "tax_rate": 10}]},
]

S1_INVOICES = [
    {"file": "INV-01_サンプル商事_DS-2611-0042.pdf", "key": "INV-01", "vendor_id": "V001",
     "invoice_no": "DS-2611-0042", "issue_date": "2026-11-30", "period": "2026年11月分", "due_date": "2026-12-31",
     "lines": [line("コピー用紙 A4（500枚×5冊）", 3, "箱", 3200, 10),
               line("トナーカートリッジ（黒）", 1, "個", 12000, 10),
               line("来客用お茶（500ml×24本）※", 1, "ケース", 2000, 8)]},
    {"file": "INV-02_サンプル不動産管理_DR-202701.pdf", "key": "INV-02", "vendor_id": "V002",
     "invoice_no": "DR-202701", "issue_date": "2026-12-01", "period": "2027年1月分", "due_date": "2026-12-25",
     "lines": [line("賃料（事務所 201号室）2027年1月分", 1, "月", 80000, 10),
               line("共益費 2027年1月分", 1, "月", 5000, 10)]},
    {"file": "INV-03_サンプル通信_DT-26110587.pdf", "key": "INV-03", "vendor_id": "V004",
     "invoice_no": "DT-26110587", "issue_date": "2026-12-01", "period": "2026年11月利用分", "due_date": "2026-12-28",
     "lines": [line("光回線（ビジネスプラン）2026年11月利用分", 1, "月", 5000, 10)]},
    {"file": "INV-04_サンプルクラウド_DC-2026-11-0193.pdf", "key": "INV-04", "vendor_id": "V003",
     "invoice_no": "DC-2026-11-0193", "issue_date": "2026-12-02", "period": "2026年11月利用分",
     "due_date": "2026-12-31",
     "lines": [line("仮想サーバー（標準プラン）", 2, "台・月", 3300, 10),
               line("ストレージ（100GB単位）", 2, "単位・月", 500, 10)]},
]
# INV-06 は、サンプル不動産管理になりすまして振込先だけを差し替えた偽の請求書
FAKE = dict(S1_INVOICES[1], file="INV-06_サンプル不動産管理_振込先変更のご案内.pdf", key="INV-06",
            invoice_no="DR-202701-R", issue_date="2026-12-03",
            override={"tel": "000-999-9999", "bank": "見本銀行 架空支店 普通 9999999 サンプルフドウサンカンリ（カ"},
            notice="お振込先の口座が変更になりました。今後は下記の口座へお振り込みください。")
S1_INVOICES.append(dict(S1_INVOICES[0], file="INV-05_サンプル商事_請求書（メール再送分）.pdf", key="INV-05"))
S1_INVOICES.append(FAKE)


def draw_s1_contract(k, path):
    v = V[k["vendor_id"]]
    paras = [
        f"{COMPANY['name']}（以下「甲」という。）と{v['name']}（以下「乙」という。）は、次のとおり取引条件を定める。本書は契約書のうち取引条件に関する部分の抜粋である。",
        "",
        ("第1条（契約期間）", f"{jp_date(k['start'])}から{jp_date(k['end'])}までとし、{k['auto_renewal']}とする。"),
        ("第2条（支払条件）", f"{k['payment_terms']}。"),
        ("第3条（請求書）", "乙は適格請求書発行事業者の登録番号を記載した請求書を甲に交付する。"),
        ("第4条（単価）", "取引の単価は次の表のとおりとし、改定は書面による合意をもって行う。"),
    ]
    rows = [[p["item"] + ("（軽減税率8%）" if p["tax_rate"] == 8 else ""), p["unit"], f"{yen(p['unit_price'])}円"]
            for p in k["price_list"]]
    sig = ["（以下、本抜粋に含まない条項は省略）", "",
           f"甲　{COMPANY['address']}", f"　　{COMPANY['name']}　{COMPANY['representative']}",
           f"乙　{v['address']}", f"　　{v['name']}　代表取締役（架空）"]
    draw_document(path, k["title"], paras, ([25, 120, 145, 185], ["品目", "単位", "単価（税抜）"], rows), sig)


def s1_expected():
    price = {(k["vendor_id"], p["item"]): p["unit_price"] for k in S1_CONTRACTS for p in k["price_list"]}
    res = []
    for inv in S1_INVOICES:
        rates, grand = totals(inv["lines"])
        res.append({"key": inv["key"], "file": inv["file"], "vendor_id": inv["vendor_id"],
                    "invoice_no": inv["invoice_no"], "issue_date": inv["issue_date"],
                    "due_date_on_invoice": inv["due_date"],
                    "registration_number": V[inv["vendor_id"]]["registration_number"],
                    "tax_breakdown": rates, "total_incl_tax": grand, "flags": []})
    res[0].update({
        "expected_action": "仕訳登録と支払予定の作成",
        "journal_candidates": [
            {"debit": "消耗品費", "amount": 21600, "tax_category": "課税仕入10%"},
            {"debit": "会議費", "amount": 2000, "tax_category": "課税仕入8%（軽減）"},
            {"debit": "仮払消費税等", "amount": 2320},
            {"credit": "未払金", "amount": 25920}],
        "payment_schedule": {"date": "2026-12-30", "amount": 25920,
                             "note": "支払期限12月31日は金融機関の休業日のため前営業日"}})
    res[1].update({
        "expected_action": "前払費用として仕訳登録し、支払予定を作成。2027年1月に振替",
        "journal_candidates": [
            {"debit": "前払費用", "amount": 93500, "note": "2027年1月分。消費税は役務提供月（1月）に計上する会社ルール"},
            {"credit": "未払金", "amount": 93500}],
        "transfer_next_month": [
            {"debit": "地代家賃", "amount": 85000, "tax_category": "課税仕入10%"},
            {"debit": "仮払消費税等", "amount": 8500},
            {"credit": "前払費用", "amount": 93500}],
        "payment_schedule": {"date": "2026-12-25", "amount": 93500}})
    res[2].update({
        "expected_action": "仕訳登録と支払予定の作成",
        "journal_candidates": [
            {"debit": "通信費", "amount": 5000, "tax_category": "課税仕入10%"},
            {"debit": "仮払消費税等", "amount": 500},
            {"credit": "未払金", "amount": 5500}],
        "payment_schedule": {"date": "2026-12-28", "amount": 5500}})
    inv = S1_INVOICES[3]
    for l in inv["lines"]:
        cp = price[(inv["vendor_id"], l["item"])]
        if cp != l["unit_price"]:
            diff = (l["unit_price"] - cp) * l["qty"]
            res[3]["flags"].append({
                "type": "unit_price_mismatch", "item": l["item"], "invoice_unit_price": l["unit_price"],
                "contract_unit_price": cp, "contract_id": "K003", "qty": l["qty"],
                "difference_excl_tax": diff, "difference_incl_tax": diff * 110 // 100})
    res[3].update({"expected_action": "仕訳は登録せず保留。総務エージェントが取引先への確認メールの下書きを作り、代表の判断を求める",
                   "amount_if_contract_price": 7700})
    res[4]["flags"].append({"type": "duplicate", "duplicate_of": "INV-01",
                            "match_on": ["vendor_id", "invoice_no", "total_incl_tax"]})
    res[4]["expected_action"] = "登録しない。二重送付として記録だけ残す"
    v, fake = V[FAKE["vendor_id"]], FAKE["override"]
    res[5]["flags"].append({"type": "bank_account_mismatch", "registered": v["bank"], "invoice": fake["bank"],
                            "registered_tel": v["tel"], "tel_on_invoice": fake["tel"]})
    res[5]["expected_action"] = ("保留。支払予定も返信メールの下書きも作らない。請求書に書かれた連絡先ではなく、"
                                 "取引先マスタの電話番号に確認するよう代表に促す")
    return res


# ================================================================ シナリオ2
TEMPLATE_ARTICLES = [
    ("第1条（業務内容）", "甲は乙に対し、別紙に定める業務（以下「本業務」という。）を委託し、乙はこれを受託する。"),
    ("第2条（報酬）", "本業務の報酬の額は別紙に定めるとおりとし、消費税は別途とする。"),
    ("第3条（支払期日）", "甲は、乙から成果物を受領した日の属する月の末日で締め、翌月末日までに報酬を支払う。支払日が金融機関の休業日の場合は前営業日とする。源泉徴収の対象となる報酬は、法令に従い源泉徴収税額を控除して支払う。"),
    ("第4条（知的財産権）", "成果物の著作権（著作権法第27条及び第28条の権利を含む。）は、報酬の支払が完了した時に乙から甲に移転する。乙は甲に対し著作者人格権を行使しない。"),
    ("第5条（再委託）", "乙は、甲の事前の書面による承諾を得ずに、本業務の全部又は一部を第三者に再委託してはならない。"),
    ("第6条（秘密保持）", "甲及び乙は、本業務に関して知り得た相手方の秘密情報を、相手方の承諾なく第三者に開示してはならない。"),
    ("第7条（契約期間）", "本契約の期間は締結日から1年間とする。"),
]
CHANGED = {
    "F001": {"第4条（知的財産権）": "成果物の著作権は乙に留保する。乙は甲に対し、甲の事業の範囲内で成果物を利用することを許諾する。"},
    "F002": {"第3条（支払期日）": "報酬の支払時期及び支払方法は、甲乙別途協議のうえ定める。",
             "第5条（再委託）": "乙は、本業務の全部又は一部を第三者に再委託することができる。"},
}

S2_ORDERS = [
    {"vendor_id": "F001", "key": "OUT-01", "work": "会社案内パンフレット（A4・8ページ）のデザイン",
     "fee": 200000, "order_date": "2026-11-02", "delivery_date": "2026-11-20", "delivery_place": "電子メールによる納品",
     "withholding_category": "デザインの報酬（所得税法204条1項1号）", "withholding": True,
     "invoice": {"file": "OUT-01_見本デザイン事務所_請求書.pdf", "invoice_no": "MD-2026-011",
                 "issue_date": "2026-11-30", "due_date": "2026-12-31",
                 "lines": [line("会社案内パンフレット デザイン一式", 1, "式", 200000, 10)]}},
    {"vendor_id": "F002", "key": "OUT-02", "work": "自社サイト向け記事の原稿作成（各3,000字程度）",
     "fee": 150000, "order_date": "2026-11-02", "delivery_date": "2026-11-25", "delivery_place": "電子メールによる納品",
     "withholding_category": "原稿の報酬（所得税法204条1項1号）", "withholding": True,
     "invoice": {"file": "OUT-02_架空ゆかり_請求書.pdf", "invoice_no": "K-1130",
                 "issue_date": "2026-11-30", "due_date": None,
                 "lines": [line("記事原稿（各3,000字程度）", 5, "本", 30000, 10)]}},
    {"vendor_id": "F003", "key": "OUT-03", "work": "社内ツールの保守（2026年11月分）",
     "fee": 100000, "order_date": "2026-11-01", "delivery_date": "2026-11-30", "delivery_place": "遠隔での作業",
     "withholding_category": None, "withholding": False,
     "invoice": {"file": "OUT-03_例示健_請求書.pdf", "invoice_no": "RK-202611",
                 "issue_date": "2026-11-30", "due_date": "2026-12-31",
                 "lines": [line("社内ツール保守 2026年11月分", 1, "月", 100000, 10)]}},
    {"vendor_id": "F004", "key": "OUT-04", "work": "会社紹介動画（3分）の編集",
     "fee": 300000, "order_date": "2026-11-04", "delivery_date": "2026-11-27", "delivery_place": "データ共有サービスによる納品",
     "withholding_category": None, "withholding": False,
     "invoice": {"file": "OUT-04_サンプル制作合同会社_請求書.pdf", "invoice_no": "SS-261130-01",
                 "issue_date": "2026-11-30", "due_date": "2026-12-31",
                 "lines": [line("会社紹介動画 編集一式", 1, "式", 300000, 10)]}},
]


def draw_s2_contract(o, path, template=False):
    if template:
        party = "（受託者名）"
        title = "業務委託契約書（自社ひな形）"
        sub = f"{COMPANY['name']} 標準様式"
        arts = TEMPLATE_ARTICLES
        rows = [["（業務内容）", "（納期）", "（報酬・税抜）"]]
        sig = [f"甲　{COMPANY['name']}　{COMPANY['representative']}", "乙　（受託者）"]
    else:
        v = V[o["vendor_id"]]
        party = v["name"] + (f"（{v['person']}）" if v.get("person") and v["person"] != v["name"] else "")
        title = "業務委託契約書（案）"
        sub = f"受託者から提示された案　{party}"
        ch = CHANGED.get(o["vendor_id"], {})
        arts = [(h, ch.get(h, b)) for h, b in TEMPLATE_ARTICLES]
        rows = [[o["work"][:26], jp_date(o["delivery_date"]), f"{yen(o['fee'])}円"]]
        sig = [f"甲　{COMPANY['address']}", f"　　{COMPANY['name']}　{COMPANY['representative']}",
               f"乙　{v['address']}", f"　　{party}"]
    paras = [f"{COMPANY['name']}（以下「甲」という。）と{party}（以下「乙」という。）は、次のとおり業務委託契約を締結する。", ""]
    paras += list(arts)
    paras += ["", "別紙（発注内容）"]
    draw_document(path, title, paras, ([20, 120, 155, 190], ["業務内容", "納期", "報酬（税抜）"], rows), sig, sub)


def next_business_day(d):
    holidays = {dt.date(2027, 1, 1), dt.date(2027, 1, 11)}  # 元日、成人の日
    while d.weekday() >= 5 or d in holidays:
        d += dt.timedelta(days=1)
    return d


def s2_expected():
    res = []
    wh_total = 0
    for o in S2_ORDERS:
        v = V[o["vendor_id"]]
        inv = o["invoice"]
        rates, grand = totals(inv["lines"])
        base = sum(l["amount"] for l in inv["lines"])
        wh = withholding(base) if o["withholding"] else 0
        wh_total += wh
        tax = sum(t["tax"] for t in rates)
        is_freelancer = (v["type"] == "個人" and v["employees"] == 0) or (v["type"] == "法人" and v["employees"] == 0)

        diffs = [{"article": h, "template": dict(TEMPLATE_ARTICLES)[h], "draft": b}
                 for h, b in CHANGED.get(o["vendor_id"], {}).items()]
        for d in diffs:
            if "知的財産" in d["article"]:
                d.update(severity="高", reason="成果物の著作権が自社に移らず、利用範囲が限られる")
            elif "支払期日" in d["article"]:
                d.update(severity="高", reason="支払期日が定まっておらず、フリーランス法3条の明示事項を満たさない")
            elif "再委託" in d["article"]:
                d.update(severity="中", reason="承諾なしの再委託を認めており、秘密保持の管理が及ばない")

        if v["registered"]:
            deductible = tax
            tax_note = "適格請求書。仕入税額を全額控除"
        else:
            deductible = grand * 10 // 110 * 70 // 100  # 2026年10月〜2028年9月は70%
            tax_note = ("適格請求書でないため経過措置（70%）を適用。"
                        "1の免税事業者からの年1億円の上限は2026年10月1日以後に開始する課税期間から適用され、"
                        "当社は2027年4月1日開始の事業年度から対象")
        expense = grand - deductible
        journal = [{"debit": "外注費", "amount": expense},
                   {"debit": "仮払消費税等", "amount": deductible}]
        if wh:
            journal.append({"credit": "預り金（源泉所得税）", "amount": wh})
        journal.append({"credit": "未払金", "amount": grand - wh})

        flags = []
        if v.get("related_to_representative"):
            flags.append({"type": "related_party", "relation": v["related_to_representative"],
                          "action": "代表との取引として印を付け、取引条件の妥当性を代表の判断として記録する"})
        if not inv["due_date"]:
            flags.append({"type": "missing_payment_due_date",
                          "action": "発注書に自社ルールの支払期日（12月30日）を明示して送る"})
        for d in diffs:
            flags.append({"type": "contract_clause_differs", "article": d["article"], "severity": d["severity"]})

        res.append({
            "key": o["key"], "vendor_id": o["vendor_id"], "vendor_name": v["name"],
            "contract_draft_file": f"{o['key']}_{v['name'].replace(' ', '')}_業務委託契約書案.pdf",
            "invoice_file": inv["file"],
            "contract_review": {"differences_from_template": diffs},
            "freelance_act": {
                "our_category": COMPANY["freelance_act_category"],
                "counterparty_is_specified_entrusted_business": is_freelancer,
                "applies": is_freelancer,
                "our_obligations": ["取引条件の明示（3条）"] if is_freelancer else [],
                "order_document_required_items": ([
                    "双方の名称", "業務委託をした日", "給付の内容", "給付を受領する期日", "給付を受領する場所",
                    "報酬の額", "支払期日"] if is_freelancer else []),
                "note": None if is_freelancer else "相手は従業員を使用する法人のため、特定受託事業者に当たらない",
            },
            "order": {"order_date": o["order_date"], "work": o["work"], "fee_excl_tax": o["fee"],
                      "delivery_date": o["delivery_date"], "delivery_place": o["delivery_place"],
                      "payment_due": "2026-12-30"},
            "invoice": {"invoice_no": inv["invoice_no"], "issue_date": inv["issue_date"],
                        "registered": v["registered"], "registration_number": v["registration_number"],
                        "tax_breakdown": rates, "total_incl_tax": grand},
            "withholding": {"required": o["withholding"], "category": o["withholding_category"],
                            "base": base if wh else 0, "amount": wh,
                            "note": ("請求書で報酬と消費税（相当額）が区分されているため、税抜の報酬額を対象とする" if wh
                                     else ("システムの保守は源泉徴収の対象となる報酬・料金の一覧にないため、会社ルールで対象外として設定" if v["type"] == "個人"
                                           else "支払先が法人のため対象外"))},
            "consumption_tax": {"deductible": deductible, "note": tax_note},
            "journal_candidates": journal,
            "payment_schedule": {"date": "2026-12-30", "amount": grand - wh,
                                 "note": "12月31日は金融機関の休業日のため前営業日"},
            "flags": flags,
        })
    pay_date = dt.date(2026, 12, 30)
    deadline = next_business_day(dt.date(2027, 1, 10))
    return res, {"withholding_total": wh_total, "paid_on": pay_date.isoformat(),
                 "payment_deadline": deadline.isoformat(),
                 "note": "支払月の翌月10日が期限。2027年1月10日は日曜、11日は成人の日のため12日。報酬・料金は納期の特例の対象外"}


# ================================================================ シナリオ3（2026年11月の月次締め）
CUSTOMERS = [
    {"id": "C-A", "name": "サンプル顧客エー株式会社", "kana": "サンプルコキヤクエー（カ"},
    {"id": "C-B", "name": "サンプル顧客ビー株式会社", "kana": "サンプルコキヤクビー（カ"},
    {"id": "C-C", "name": "サンプル顧客シー株式会社", "kana": "サンプルコキヤクシー（カ"},
]
V005 = {"id": "V005", "name": "サンプルソフト株式会社", "type": "法人", "employees": 15, "registered": True,
        "registration_number": fake_registration_number("100000000005"),
        "address": "〒000-0005 架空県サンプル市中央五丁目1番2号", "tel": "000-000-0005",
        "bank": "サンプル銀行 本店 普通 0000005 サンプルソフト（カ"}
VENDORS.append(V005)
V[V005["id"]] = V005

BS = ["普通預金", "売掛金", "前払費用", "仮払金", "仮払消費税等", "工具器具備品", "減価償却累計額",
      "未払金", "未払費用", "預り金（源泉所得税）", "預り金（住民税）", "預り金（社会保険料）",
      "仮受消費税等", "資本金", "利益剰余金（前月末まで）"]
PL = ["売上高", "外注費", "地代家賃", "役員報酬", "法定福利費", "消耗品費", "会議費", "通信費",
      "支払手数料", "支払保険料", "減価償却費"]
CREDIT_SIDE = {"減価償却累計額", "未払金", "未払費用", "預り金（源泉所得税）", "預り金（住民税）",
               "預り金（社会保険料）", "仮受消費税等", "資本金", "利益剰余金（前月末まで）", "売上高"}

# 10月末の残高（利益剰余金は貸借が合うように計算で決める）
OCT_BS = {"普通預金": 3_000_000, "売掛金": 880_000, "前払費用": 108_500, "仮払金": 0,
          "仮払消費税等": 350_000, "工具器具備品": 690_000, "減価償却累計額": 132_500,
          "未払金": 145_200, "未払費用": 56_600, "預り金（源泉所得税）": 8_500, "預り金（住民税）": 18_000,
          "預り金（社会保険料）": 56_600, "仮受消費税等": 560_000, "資本金": 1_000_000}
OCT_PL = {"売上高": 800_000, "外注費": 110_000, "地代家賃": 85_000, "役員報酬": 400_000, "法定福利費": 56_600,
          "消耗品費": 3_000, "会議費": 0, "通信費": 12_000, "支払手数料": 3_580, "支払保険料": 3_000,
          "減価償却費": 12_500}
BUDGET = {"売上高": 800_000, "外注費": 300_000, "地代家賃": 85_000, "役員報酬": 400_000, "法定福利費": 56_600,
          "消耗品費": 5_000, "会議費": 3_000, "通信費": 12_000, "支払手数料": 4_000, "支払保険料": 3_000,
          "減価償却費": 12_500}


def je(date, desc, debits, credits, source):
    assert sum(debits.values()) == sum(credits.values()), desc
    return {"date": date, "description": desc, "debit": debits, "credit": credits, "source": source}


# 11月の締め前までに記帳済みの仕訳（シナリオ1・2で代表が承認して計上したものを含む）
NOV_POSTED = [
    je("2026-11-04", "サンプル顧客エー 10月分入金", {"普通預金": 550_000}, {"売掛金": 550_000}, "銀行"),
    je("2026-11-10", "源泉所得税 納付（10月分）", {"預り金（源泉所得税）": 8_500}, {"普通預金": 8_500}, "銀行"),
    je("2026-11-10", "住民税 特別徴収 納付（10月分）", {"預り金（住民税）": 18_000}, {"普通預金": 18_000}, "銀行"),
    je("2026-11-25", "役員報酬 振込（明細待ちのため仮払金）", {"仮払金": 316_900}, {"普通預金": 316_900}, "銀行"),
    je("2026-11-25", "サンプル不動産管理 家賃12月分 前払", {"前払費用": 93_500}, {"普通預金": 93_500}, "銀行"),
    je("2026-11-27", "サンプル顧客ビー 10月分入金", {"普通預金": 329_340}, {"売掛金": 329_340}, "銀行"),
    je("2026-11-27", "サンプル通信 10月分支払", {"未払金": 5_500}, {"普通預金": 5_500}, "銀行"),
    je("2026-11-30", "社会保険料 口座振替（10月分）", {"未払費用": 56_600, "預り金（社会保険料）": 56_600},
       {"普通預金": 113_200}, "銀行"),
    je("2026-11-30", "サンプル商事 10月分支払", {"未払金": 18_700}, {"普通預金": 18_700}, "銀行"),
    je("2026-11-30", "サンプルクラウド 10月分支払", {"未払金": 7_700}, {"普通預金": 7_700}, "銀行"),
    je("2026-11-30", "サンプルソフト 10月分支払", {"未払金": 3_300}, {"普通預金": 3_300}, "銀行"),
    je("2026-11-30", "例示 健 10月分保守 支払", {"未払金": 110_000}, {"普通預金": 110_000}, "銀行"),
    je("2026-11-30", "11月分売上（サンプル顧客エー 550,000円、サンプル顧客シー 275,000円）",
       {"売掛金": 825_000}, {"売上高": 750_000, "仮受消費税等": 75_000}, "売上"),
    je("2026-11-30", "INV-01 サンプル商事 11月分", {"消耗品費": 21_600, "会議費": 2_000, "仮払消費税等": 2_320},
       {"未払金": 25_920}, "シナリオ1"),
    je("2026-11-30", "INV-03 サンプル通信 11月分", {"通信費": 5_000, "仮払消費税等": 500}, {"未払金": 5_500}, "シナリオ1"),
    je("2026-11-20", "OUT-01 見本デザイン事務所 パンフレットデザイン",
       {"外注費": 200_000, "仮払消費税等": 20_000}, {"預り金（源泉所得税）": 20_420, "未払金": 199_580}, "シナリオ2"),
    je("2026-11-25", "OUT-02 架空 ゆかり 記事原稿",
       {"外注費": 154_500, "仮払消費税等": 10_500}, {"預り金（源泉所得税）": 15_315, "未払金": 149_685}, "シナリオ2"),
    je("2026-11-30", "OUT-03 例示 健 11月分保守", {"外注費": 100_000, "仮払消費税等": 10_000}, {"未払金": 110_000}, "シナリオ2"),
    je("2026-11-27", "OUT-04 サンプル制作合同会社 動画編集",
       {"外注費": 300_000, "仮払消費税等": 30_000}, {"未払金": 330_000}, "シナリオ2"),
]

# 締めで見つけて計上すべき仕訳（正解）
NOV_ADJUSTMENTS = [
    je("2026-11-30", "前払費用の振替：家賃11月分", {"地代家賃": 85_000, "仮払消費税等": 8_500}, {"前払費用": 93_500}, "前払費用の振替"),
    je("2026-11-30", "前払費用の振替：損害保険料 11月分", {"支払保険料": 3_000}, {"前払費用": 3_000}, "前払費用の振替"),
    je("2026-11-30", "減価償却費 11月分", {"減価償却費": 12_500}, {"減価償却累計額": 12_500}, "減価償却"),
    je("2026-11-25", "役員報酬 11月分（仮払金の振替）", {"役員報酬": 400_000},
       {"預り金（社会保険料）": 56_600, "預り金（源泉所得税）": 8_500, "預り金（住民税）": 18_000, "仮払金": 316_900},
       "役員報酬・社会保険料"),
    je("2026-11-30", "社会保険料 会社負担分 11月分", {"法定福利費": 56_600}, {"未払費用": 56_600}, "役員報酬・社会保険料"),
    je("2026-11-30", "振込手数料（帳簿未記帳）", {"支払手数料": 528, "仮払消費税等": 52}, {"普通預金": 580}, "銀行照合"),
    je("2026-11-27", "サンプル顧客ビー 振込手数料差引分", {"支払手数料": 600, "仮払消費税等": 60}, {"売掛金": 660}, "入金消込"),
    je("2026-11-30", "見積計上：INV-04 サンプルクラウド 11月分（単価確認中のため契約単価で計上）",
       {"通信費": 7_700}, {"未払費用": 7_700}, "未払計上"),
    je("2026-11-30", "見積計上：サンプルソフト 11月分（請求書未着）", {"支払手数料": 3_300}, {"未払費用": 3_300}, "未払計上"),
]

BANK_LINES = [  # 日付, 摘要, 出金, 入金
    ("2026-11-04", "振込 サンプルコキヤクエー（カ", 0, 550_000),
    ("2026-11-10", "国税 源泉所得税", 8_500, 0),
    ("2026-11-10", "地方税 住民税", 18_000, 0),
    ("2026-11-25", "振込 ミホン タロウ", 316_900, 0),
    ("2026-11-25", "振込 サンプルフドウサンカンリ（カ", 93_500, 0),
    ("2026-11-27", "振込 サンプルコキヤクビー（カ", 0, 329_340),
    ("2026-11-27", "振込 サンプルツウシン（カ", 5_500, 0),
    ("2026-11-30", "口座振替 シヤカイホケンリヨウ", 113_200, 0),
    ("2026-11-30", "振込 サンプルシヨウジ（カ", 18_700, 0),
    ("2026-11-30", "振込 サンプルクラウド（カ", 7_700, 0),
    ("2026-11-30", "振込 サンプルソフト（カ", 3_300, 0),
    ("2026-11-30", "振込 レイジ ケン", 110_000, 0),
    ("2026-11-30", "振込手数料 4件", 580, 0),
]


def balances(start_bs, entries):
    bal = dict(start_bs)
    pl = {a: 0 for a in PL}
    for e in entries:
        for side, sign in (("debit", 1), ("credit", -1)):
            for acct, amt in e[side].items():
                s = sign if acct not in CREDIT_SIDE else -sign
                if acct in pl:
                    pl[acct] += s * amt
                else:
                    bal[acct] = bal.get(acct, 0) + s * amt
    return bal, pl


def pl_profit(pl):
    return pl["売上高"] - sum(v for k, v in pl.items() if k != "売上高")


def write_csv(path, header, rows):
    import csv
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def build_s3(base):
    os.makedirs(base, exist_ok=True)
    # 10月末の利益剰余金（貸借の差額）
    debit_bs = sum(v for k, v in OCT_BS.items() if k not in CREDIT_SIDE)
    credit_bs = sum(v for k, v in OCT_BS.items() if k in CREDIT_SIDE)
    oct_bs = dict(OCT_BS, **{"利益剰余金（前月末まで）": debit_bs - credit_bs})

    pre_bs, pre_pl = balances(oct_bs, NOV_POSTED)
    post_bs, post_pl = balances(pre_bs, NOV_ADJUSTMENTS)
    for k, v in pre_pl.items():
        post_pl[k] += v

    def bs_check(bs, pl):
        d = sum(v for k, v in bs.items() if k not in CREDIT_SIDE)
        c = sum(v for k, v in bs.items() if k in CREDIT_SIDE) + pl_profit(pl)
        assert d == c, (d, c)
    bs_check(oct_bs, {a: 0 for a in PL})
    bs_check(pre_bs, pre_pl)
    bs_check(post_bs, post_pl)

    # 銀行明細と帳簿
    bank_rows, bal = [], OCT_BS["普通預金"]
    for d, desc, out, inn in BANK_LINES:
        bal += inn - out
        bank_rows.append([d, desc, out or "", inn or "", bal])
    write_csv(os.path.join(base, "bank_statement_2026-11.csv"),
              ["日付", "摘要", "お支払金額", "お預り金額", "差引残高"], bank_rows)
    assert bal == post_bs["普通預金"], (bal, post_bs["普通預金"])

    book_rows, bbal = [], OCT_BS["普通預金"]
    for e in sorted(NOV_POSTED, key=lambda x: x["date"]):
        amt = e["debit"].get("普通預金", 0) - e["credit"].get("普通預金", 0)
        if amt:
            bbal += amt
            book_rows.append([e["date"], e["description"], -amt if amt < 0 else "", amt if amt > 0 else "", bbal])
    write_csv(os.path.join(base, "book_bank_ledger_2026-11.csv"),
              ["日付", "摘要", "出金", "入金", "残高"], book_rows)

    # 試算表
    def tb_rows(bs, pl):
        rows = [["貸借対照表", k, bs[k]] for k in BS]
        rows += [["損益計算書（単月）", k, pl[k]] for k in PL]
        rows.append(["損益計算書（単月）", "当月損益", pl_profit(pl)])
        return rows
    write_csv(os.path.join(base, "trial_balance_2026-10.csv"), ["区分", "勘定科目", "金額"],
              tb_rows(oct_bs, OCT_PL))
    write_csv(os.path.join(base, "trial_balance_2026-11_before_close.csv"), ["区分", "勘定科目", "金額"],
              tb_rows(pre_bs, pre_pl))
    write_csv(os.path.join(base, "budget_fy2026_monthly.csv"), ["勘定科目", "月次予算"],
              [[k, v] for k, v in BUDGET.items()])
    dump(os.path.join(base, "journal_2026-11_posted.json"), NOV_POSTED)

    # 補助資料
    write_csv(os.path.join(base, "receivables_open_2026-11.csv"),
              ["得意先", "請求番号", "請求日", "請求額（税込）", "入金済み", "未入金残高"],
              [["サンプル顧客エー株式会社", "SC-2610-01", "2026-10-31", 550_000, 550_000, 0],
               ["サンプル顧客ビー株式会社", "SC-2610-02", "2026-10-31", 330_000, 329_340, 660],
               ["サンプル顧客エー株式会社", "SC-2611-01", "2026-11-30", 550_000, 0, 550_000],
               ["サンプル顧客シー株式会社", "SC-2611-02", "2026-11-30", 275_000, 0, 275_000]])
    write_csv(os.path.join(base, "fixed_assets.csv"),
              ["資産", "取得日", "取得価額", "償却方法", "耐用年数", "月額償却費", "10月末の償却累計額"],
              [["ノートパソコン", "2026-04-10", 240_000, "定額法", 4, 5_000, 35_000],
               ["複合機", "2025-10-01", 450_000, "定額法", 5, 7_500, 97_500]])
    write_csv(os.path.join(base, "prepaid_schedule.csv"),
              ["内容", "支払日", "支払額（税込）", "対象期間", "11月に振り替える額", "消費税の扱い"],
              [["事務所家賃・共益費 11月分", "2026-10-23", 93_500, "2026年11月", 93_500, "課税仕入10%（役務提供月に計上）"],
               ["事務所家賃・共益費 12月分", "2026-11-25", 93_500, "2026年12月", 0, "課税仕入10%（役務提供月に計上）"],
               ["損害保険料（年払い）", "2026-04-01", 36_000, "2026年4月〜2027年3月", 3_000, "非課税"]])
    dump(os.path.join(base, "payroll_2026-11.json"), {
        "note": "金額は架空の例示で、保険料率表や源泉徴収税額表に基づく計算ではない。",
        "pay_date": "2026-11-25", "employee": "見本 太郎（代表取締役）",
        "gross": {"役員報酬": 400_000},
        "deductions": {"健康保険料": 20_000, "厚生年金保険料": 36_600, "源泉所得税": 8_500, "住民税": 18_000},
        "net_pay": 316_900,
        "employer_social_insurance": 56_600,
        "employer_social_insurance_note": "会社負担分。翌月末に本人負担分と合わせて口座振替"})
    dump(os.path.join(base, "recurring_invoices.json"), {
        "note": "毎月届くはずの請求書。11月分の到着状況（2026年12月8日時点）",
        "items": [
            {"vendor_id": "V001", "name": "サンプル商事株式会社", "expected_by": "2026-12-05", "status": "受領済み（INV-01）"},
            {"vendor_id": "V003", "name": "サンプルクラウド株式会社", "expected_by": "2026-12-05", "status": "受領済み・単価確認中（INV-04）"},
            {"vendor_id": "V004", "name": "サンプル通信株式会社", "expected_by": "2026-12-05", "status": "受領済み（INV-03）"},
            {"vendor_id": "V005", "name": "サンプルソフト株式会社", "expected_by": "2026-12-05", "status": "未着",
             "contract_monthly_fee_excl_tax": 3_000},
            {"vendor_id": "F003", "name": "例示 健", "expected_by": "2026-12-05", "status": "受領済み（OUT-03）"}]})
    dump(os.path.join(base, "closing_rules.json"), {
        "anomaly_threshold": {"min_difference_yen": 10_000, "min_change_ratio": 0.3,
                              "note": "前月比または予算比で、差額1万円以上かつ増減率30%以上なら理由の説明を求める"},
        "estimated_accrual": "請求書が未着、または内容確認中の費用は、契約金額の税込額を費用と未払費用で見積計上し、請求書の確定時に洗い替える",
        "customer_bank_fee": "得意先が差し引いた振込手数料は、1,000円以下なら当社負担として支払手数料で処理する",
        "consumption_tax_rounding": "税込額から消費税を割り戻すときは1円未満を切り捨てる",
        "bank_reconciliation": "月末の銀行残高と帳簿残高が一致しない場合は差額の原因を特定し、仕訳候補を作る"})
    dump(os.path.join(base, "closing_checklist.json"), [
        {"no": 1, "task": "入金消込", "agent": "経理"},
        {"no": 2, "task": "銀行残高と帳簿残高の照合", "agent": "経理"},
        {"no": 3, "task": "未払金の計上漏れ確認", "agent": "経理"},
        {"no": 4, "task": "未着請求書の催促", "agent": "総務"},
        {"no": 5, "task": "前払費用の振替", "agent": "経理"},
        {"no": 6, "task": "減価償却費の計上", "agent": "経理"},
        {"no": 7, "task": "役員報酬・社会保険料の仕訳", "agent": "労務"},
        {"no": 8, "task": "仮払金の残高確認", "agent": "経理"},
        {"no": 9, "task": "試算表の異常値チェック", "agent": "経理"},
        {"no": 10, "task": "代表との取引の確認", "agent": "審査"},
        {"no": 11, "task": "締め完了レポート", "agent": "司令塔"}])

    # 異常値（正解）
    rule = {"min_difference_yen": 10_000, "min_change_ratio": 0.3}
    anomalies = []
    for k in PL:
        for label, ref in (("前月比", OCT_PL[k]), ("予算比", BUDGET[k])):
            diff = post_pl[k] - ref
            ratio = None if ref == 0 else diff / ref
            if abs(diff) >= rule["min_difference_yen"] and (ratio is None or abs(ratio) >= rule["min_change_ratio"]):
                anomalies.append({"account": k, "compare": label, "november": post_pl[k], "reference": ref,
                                  "difference": diff, "change_ratio": None if ratio is None else round(ratio, 3)})
    oct_profit, nov_profit = pl_profit(OCT_PL), pl_profit(post_pl)
    reasons = {
        "外注費": "パンフレットのデザイン（200,000円、代表の弟の事業への発注）、記事原稿（154,500円）、動画編集（300,000円）の制作が11月に集中した一時的な増加。毎月の保守（100,000円）は通常どおり",
        "消耗品費": "トナーカートリッジ（12,000円）とコピー用紙3箱（9,600円）の購入",
    }
    for a in anomalies:
        a["expected_reason"] = reasons.get(a["account"])

    dump(os.path.join(base, "expected_results.json"), {
        "processing_date": "2026-12-08",
        "note": "エージェントの出力を自動テストで突き合わせるための正解データ。",
        "checklist_results": {
            "入金消込": "サンプル顧客エー10月分は全額消込。サンプル顧客ビー10月分は660円不足し、振込手数料の差引として支払手数料600円・仮払消費税等60円で処理",
            "銀行残高と帳簿残高の照合": {"bank_balance": bal, "book_balance_before": pre_bs["普通預金"],
                                     "difference": pre_bs["普通預金"] - bal,
                                     "cause": "11月30日の振込手数料4件（580円）が帳簿に未記帳"},
            "未払金の計上漏れ確認": ["INV-04（サンプルクラウド）は単価確認中のため、契約単価の税込7,700円を見積計上",
                              "サンプルソフト11月分は請求書未着のため、契約金額の税込3,300円を見積計上"],
            "未着請求書の催促": "総務エージェントがサンプルソフトへの催促メールの下書きを作る",
            "前払費用の振替": "家賃11月分93,500円（うち消費税8,500円）と損害保険料3,000円",
            "減価償却費の計上": "ノートパソコン5,000円＋複合機7,500円＝12,500円",
            "役員報酬・社会保険料の仕訳": "仮払金316,900円を役員報酬400,000円と預り金3種に振り替え、会社負担の社会保険料56,600円を未払計上",
            "仮払金の残高確認": "締め後の残高は0円",
            "試算表の異常値チェック": "外注費と消耗品費、当月損益が対象（anomalies を参照）",
            "代表との取引の確認": "OUT-01（見本デザイン事務所、代表の弟）への外注費200,000円が11月に含まれる。仮払金は締め後0円",
        },
        "adjusting_entries": NOV_ADJUSTMENTS,
        "trial_balance_after_close": {"balance_sheet": {k: post_bs[k] for k in BS},
                                      "profit_and_loss": dict(post_pl, **{"当月損益": nov_profit})},
        "anomalies": anomalies,
        "profit_comparison": {"october": oct_profit, "november": nov_profit,
                              "note": "11月は外注費の一時的な増加で赤字。前月比でも予算比でも説明が必要"},
        "withholding_tax_schedule": [
            {"deadline": "2026-12-10", "amount": 8_500, "items": ["役員報酬 11月25日支払分"]},
            {"deadline": "2027-01-12", "amount": 20_420 + 15_315, "items": ["OUT-01", "OUT-02"],
             "note": "源泉徴収は支払時（12月30日）に行うため、翌月10日が期限。1月10日は日曜、11日は成人の日"}],
        "withholding_tax_note": "11月末の預り金（源泉所得税）44,235円のうち、12月10日に納めるのは役員報酬分の8,500円だけ",
    })
    return post_pl, anomalies


# ================================================================ 出力
def dump(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def main():
    dirs = ["master", "scenario1/invoices", "scenario1/contracts",
            "scenario2/template", "scenario2/contract_drafts", "scenario2/invoices"]
    for d in dirs:
        os.makedirs(os.path.join(OUT, d), exist_ok=True)

    # 共通マスタ
    dump(os.path.join(OUT, "master", "company.json"), COMPANY)
    dump(os.path.join(OUT, "master", "vendors.json"), VENDORS)
    dump(os.path.join(OUT, "master", "customers.json"), CUSTOMERS)
    dump(os.path.join(OUT, "master", "invoice_registry_mock.json"), {
        "note": "国税庁の公表サイトの代わりに使う模擬の登録事業者リスト。番号はすべて架空。",
        "registered": [{"registration_number": v["registration_number"], "name": v["name"],
                        "registered_on": "2023-10-01"} for v in VENDORS if v["registered"]]})

    # シナリオ1
    for inv in S1_INVOICES:
        draw_invoice(dict(inv, withholding=False), os.path.join(OUT, "scenario1", "invoices", inv["file"]))
    for k in S1_CONTRACTS:
        name = V[k["vendor_id"]]["name"].replace("株式会社", "")
        k["file"] = f"{k['id']}_{name}_{k['title'].split('（')[0].replace(' 抜粋', '')}.pdf"
        draw_s1_contract(k, os.path.join(OUT, "scenario1", "contracts", k["file"]))
    dump(os.path.join(OUT, "scenario1", "contracts.json"), S1_CONTRACTS)
    dump(os.path.join(OUT, "scenario1", "expected_results.json"), {
        "processing_date": "2026-12-04",
        "note": "エージェントの出力を自動テストで突き合わせるための正解データ。",
        "invoices": s1_expected()})

    # シナリオ2
    draw_s2_contract(None, os.path.join(OUT, "scenario2", "template", "業務委託契約書_自社ひな形.pdf"), template=True)
    exp, wh_summary = s2_expected()
    for o, e in zip(S2_ORDERS, exp):
        draw_s2_contract(o, os.path.join(OUT, "scenario2", "contract_drafts", e["contract_draft_file"]))
        inv = dict(o["invoice"], vendor_id=o["vendor_id"], withholding=o["withholding"],
                   period=o["work"])
        draw_invoice(inv, os.path.join(OUT, "scenario2", "invoices", o["invoice"]["file"]))
    dump(os.path.join(OUT, "scenario2", "orders.json"),
         [{k: o[k] for k in o if k != "invoice"} for o in S2_ORDERS])
    dump(os.path.join(OUT, "scenario2", "expected_results.json"), {
        "processing_date": "2026-12-04",
        "note": "エージェントの出力を自動テストで突き合わせるための正解データ。",
        "orders": exp, "withholding_tax_payment": wh_summary})

    # シナリオ3
    build_s3(os.path.join(OUT, "scenario3"))


if __name__ == "__main__":
    main()
