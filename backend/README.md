# backend

エージェント（LangGraph）と実行係（Python）。現在はシナリオ1（請求書の処理）が手元で最後まで動きます。

## 構成

| ファイル | 役割 |
| --- | --- |
| `src/backoffice/scenario1.py` | シナリオ1のグラフ：司令塔 → 書類読み取り → 法務 → 経理 → 総務 → 計画のとりまとめ → 審査 |
| `src/backoffice/tools.py` | 契約単価の照合、振込先の口座の照合、二重送付、登録番号、金額の整合性（答えが一つに決まるものはコードで判定） |
| `src/backoffice/rules/` | 営業日・源泉徴収・経過措置などのルール。数値は `rules.json` で管理 |
| `src/backoffice/llm/bedrock.py` | Amazon Bedrock の Converse API。出力の形はツールで固定 |
| `src/backoffice/llm/offline.py` | AWSなしでテストを回すための代役 |
| `src/backoffice/plan.py` | 実行計画のハッシュと元データの指紋 |
| `src/backoffice/executor.py` | 実行係と監査ログ |
| `src/backoffice/cli.py` | 手元で一連の流れを動かすコマンド |
| `src/backoffice/aws/` | Lambda の処理、DynamoDB の保存先、AWS上の仕組みを操作するコマンド |

## 安全装置

- エージェントは書き込みをしない。出力は実行計画だけ
- 審査エージェントは、作成エージェントの判断を見ずに書類だけから見立てを出し、計画とコードで突き合わせる
- 請求書の振込先が、取引先マスタに登録してある口座と違えば保留にする。支払予定には、請求書の記載ではなく登録してある口座を使う
- 実行係は、次のどれかに当たれば何も書き込まずに止まる
  - 承認後に計画が書き換わった
  - 計画を作った後に元データ（請求書・マスタ・契約）が変わった
  - 同じ承認ですでに実行した、または同じ取引先・請求番号の仕訳がすでにある
- 監査ログは追記だけ

## 動かし方（Windows PowerShell）

```powershell
cd C:\dev\backoffice-agents\backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# テスト（正解データとの突き合わせ）
pytest

# 一連の流れ（オフライン版）
backoffice plan --llm offline --out plan.json
backoffice show plan.json
backoffice verify plan.json
backoffice approve plan.json --by "見本 太郎"
backoffice execute plan.json approval.json
```

`Activate.ps1` が実行ポリシーで止められる場合は、先に `Set-ExecutionPolicy -Scope Process RemoteSigned` を実行してください。

## Bedrock で動かす

AWSの認証情報を設定したうえで、`--llm bedrock` を指定します。モデルとリージョンは環境変数で変えられます。

| 環境変数 | 既定値 |
| --- | --- |
| `BEDROCK_REGION` | `ap-southeast-2` |
| `CREATOR_MODEL_ID` | `au.anthropic.claude-haiku-4-5-20251001-v1:0` |
| `REVIEWER_MODEL_ID` | `au.anthropic.claude-sonnet-4-6` |

```powershell
backoffice plan --llm bedrock --out plan.json
backoffice verify plan.json
```

AWSへの配置と動かし方は [infra/README.md](../infra/README.md) を参照してください。
