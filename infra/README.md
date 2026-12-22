# infra

AWS CDK（TypeScript）による構成管理です。計画から実行までを Step Functions でつなぎます。

```
計画を作る（作成エージェント） → 一次確認（審査エージェント） → 代表の承認を待つ → 実行係
      ↑                                                                          │
      └──────── 承認後に計画や元データが変わっていたら作り直す ─────────┘
```

## 権限の分け方

「エージェントに実行させない」を IAM で守ります。`npm test` で、この表が崩れていないかを確かめています。

| Lambda | 計画 | 承認 | 模擬会計 | 監査ログ | モデル |
| --- | --- | --- | --- | --- | --- |
| Planner（作成） | 書き込み | − | − | 追記 | 作成用だけ |
| Reviewer（審査） | 読み取り・更新 | − | − | 追記 | 審査用だけ |
| RequestApproval | 読み取り・更新 | − | − | 追記 | − |
| Approve（代表が画面から呼ぶ） | 読み取り・更新 | **書き込み** | − | 追記 | − |
| Web（画面用のAPI） | 読み取り | − | 読み取り | 追記・読み取り | − |
| Executor（実行係） | 読み取り・更新 | 読み取り | **書き込み** | 追記 | − |

画面は CloudFront、ログインは Cognito、API は API Gateway です。API はすべてログインが必要で、承認の受付だけは Web を通らず Approve に直接つながります。

監査ログの更新と削除は、すべての Lambda で明示的に拒否しています。DynamoDB の PutItem は同じキーの行を上書きできてしまい、IAM だけでは防げないため、キーを毎回新しく作り、「まだない行にだけ書く」という条件を付けています。

## デプロイ（PowerShell）

必要なもの：Node.js 22、Python 3.11 以降、AWS CLI v2（認証済み）。Docker は要りません。

`npm` や `npx` が「スクリプトの実行が無効」で止まる場合は、`npm.cmd` / `npx.cmd` と書き換えてください。

### 1. モデルを使えるか、手元で確かめる

デプロイの前に、手元のPCから Bedrock を呼んで、正解データと突き合わせます。

```powershell
cd C:\dev\backoffice-agents\backend
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
backoffice plan --llm bedrock --out plan.json
backoffice verify plan.json
```

エラーになったら：

- 「use case details have not been submitted」→ AWS コンソールの Amazon Bedrock →「モデルカタログ」で利用目的を登録する
- モデルを使えない（AccessDenied、モデルIDが無効など）→ 使えるモデルを次のコマンドで探し、作成と審査に**別々の**モデルを指定する

```powershell
aws bedrock list-inference-profiles --region ap-southeast-2 --query "inferenceProfileSummaries[].inferenceProfileId" --output text
$env:CREATOR_MODEL_ID = "<作成用のモデルID>"
$env:REVIEWER_MODEL_ID = "<審査用のモデルID>"
```

### 2. AWSに構築する

```powershell
cd C:\dev\backoffice-agents\infra
npm ci
npm run bundle
npx cdk deploy
```

- モデルを変えるときは `npx cdk deploy -c creatorModelId=... -c reviewerModelId=...`
- リージョンの既定はシドニー（`ap-southeast-2`）。このアカウントとリージョンで CDK を初めて使うときだけ、先に `npx cdk bootstrap` が必要

### 3. 動かす

最初の1回だけ、請求書をS3に置き、代表のアカウントを作ります。仮のパスワードがメールで届くので、表示された「画面」のURLを開いてログインし、新しいパスワード（12文字以上、英大文字・小文字・数字を含む）を決めてください。

```powershell
cd C:\dev\backoffice-agents\backend
backoffice aws upload
backoffice aws user --email "<メールアドレス>" --name "見本 太郎"
```

画面で「新しく計画を作る」→ 6件を確認 →「承認して実行する」と進みます。同じことはコマンドでもできます。

```powershell
backoffice aws upload                        # 請求書とマスタをS3に置く（正解データは送らない）
backoffice aws start                         # 計画と一次確認。承認待ちで止まる
backoffice aws show --out plan.json          # 計画の内容を見る
backoffice verify plan.json                  # 正解データと突き合わせる
backoffice aws approve --by "見本 太郎"       # 代表が承認 → 実行係が動く
backoffice aws ledger                        # 模擬会計に書かれた内容
backoffice aws audit                         # 監査ログ
```

差し戻すときは `backoffice aws reject --by "見本 太郎" --reason "理由"`、もう一度デモをするときは `backoffice aws reset` で模擬会計を空にします（監査ログは残ります）。

### 安全装置を試す

- **承認後の変更**：承認は計画のハッシュに対して行うので、承認後に計画か請求書・契約が変わると実行係は止まり、計画から作り直して代表の確認に戻る
- **二重登録**：reset せずに start から approve までもう一度行うと、同じ請求書の仕訳があるため実行係が止まる

## コードを変えたとき

```powershell
npm run bundle
npx cdk deploy
```

`npm run bundle` は、画面（`frontend/dist`）と Lambda の一式（`.build/lambda`）の両方を作ります。

## 片付け

```powershell
npx cdk destroy
```

中身はすべて架空のデータなので、S3・テーブル・ログもまとめて消えます。
