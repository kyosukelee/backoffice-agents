"""手元からAWS上の仕組みを操作するコマンド（backoffice aws …）。ふだんは画面を使う。"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from pathlib import Path

import boto3
from boto3.dynamodb.conditions import Key

from ..plan import plan_hash
from ..schemas import ExecutionPlan
from .handlers import WAITING
from .store import DynamoStore

STACK = "BackofficeAgents"
_FAILED = {"FAILED", "TIMED_OUT", "ABORTED"}


class Remote:
    def __init__(self, region: str, state_dir: Path):
        boto3.setup_default_session(region_name=region)
        stacks = boto3.client("cloudformation").describe_stacks(StackName=STACK)["Stacks"]
        self.out = {o["OutputKey"]: o["OutputValue"] for o in stacks[0]["Outputs"]}
        self.state_path = state_dir / "aws.json"
        self.sfn = boto3.client("stepfunctions")

    def state(self) -> dict:
        return json.loads(self.state_path.read_text(encoding="utf-8")) if self.state_path.exists() else {}

    def save(self, **kw) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps({**self.state(), **kw}), encoding="utf-8")

    def store(self, run_id: str) -> DynamoStore:
        o = self.out
        return DynamoStore(o["PlansTable"], o["ApprovalsTable"], o["LedgerTable"], o["AuditTable"], run_id)

    def run_id(self, given: str | None) -> str:
        rid = given or self.state().get("run_id")
        if not rid:
            raise SystemExit("まだ実行していません。先に backoffice aws start を実行してください。")
        return rid

    def wait(self, run_id: str, until: set[str]) -> str:
        """指定した状態になるか、Step Functions が終わるまで待つ。"""
        arn = self.out["StateMachineArn"].replace(":stateMachine:", ":execution:") + ":" + run_id
        last = None
        while True:
            ex = self.sfn.describe_execution(executionArn=arn)
            item = self.store(run_id).plans.get_item(Key={"run_id": run_id}).get("Item") or {}
            status = item.get("status", "計画を作成中")
            if status != last:
                print(f"  {status}")
                last = status
            if status in until or ex["status"] != "RUNNING":
                if ex["status"] in _FAILED:
                    raise SystemExit(f"止まりました：{ex.get('error', ex['status'])}\n{ex.get('cause', '')[:1500]}")
                return status
            time.sleep(3)


def upload(r: Remote, samples: Path) -> None:
    """請求書・契約・マスタを S3 に置く。正解データは、エージェントから見えないように送らない。"""
    files = [samples / "master" / n for n in ("company.json", "vendors.json", "invoice_registry_mock.json")]
    files += [samples / "scenario1" / "contracts.json", *sorted((samples / "scenario1" / "invoices").glob("*.pdf"))]
    s3 = boto3.client("s3")
    for f in files:
        s3.upload_file(str(f), r.out["DocumentsBucket"], f.relative_to(samples).as_posix())
    print(f"{len(files)}件を S3 に置きました")


def user(r: Remote, email: str, name: str) -> None:
    """画面にログインできる代表のアカウントを作る。仮のパスワードはメールで届く。"""
    idp, pool = boto3.client("cognito-idp"), r.out["UserPoolId"]
    attrs = [{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}, {"Name": "name", "Value": name}]
    try:
        idp.admin_create_user(UserPoolId=pool, Username=email, UserAttributes=attrs, DesiredDeliveryMediums=["EMAIL"])
        print(f"{email} に仮のパスワードを送りました")
    except idp.exceptions.UsernameExistsException:
        idp.admin_update_user_attributes(UserPoolId=pool, Username=email, UserAttributes=attrs)
        print(f"{email} は登録済みです。名前を「{name}」にしました")
    idp.admin_add_user_to_group(UserPoolId=pool, Username=email, GroupName="representative")
    print(f"画面：{r.out['AppUrl']}")


def start(r: Remote, processing_date: str) -> None:
    run_id = f"s1-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
    r.sfn.start_execution(stateMachineArn=r.out["StateMachineArn"], name=run_id,
                          input=json.dumps({"processing_date": processing_date}))
    r.save(run_id=run_id)
    print(f"開始しました：{run_id}")
    if r.wait(run_id, {WAITING}) == WAITING:
        print("代表の承認を待っています。backoffice aws show で内容を確認してください。")


def show(r: Remote, run_id: str | None, printer) -> None:
    rid = r.run_id(run_id)
    plan, item = r.store(rid).get_plan()
    print(f"状態：{item['status']}" + (f"（{item['reason']}）" if item.get("reason") else ""))
    for e in plan.events:
        print(e)
    printer(plan)
    r.save(run_id=rid, seen={"run_id": rid, "plan_hash": plan_hash(plan)})


def decide(r: Remote, run_id: str | None, by: str, decision: str, reason: str = "") -> None:
    rid = r.run_id(run_id)
    seen = r.state().get("seen", {})
    if seen.get("run_id") != rid:
        raise SystemExit("先に backoffice aws show で計画の内容を確認してください。")
    plan, _ = r.store(rid).get_plan()
    resp = boto3.client("lambda").invoke(
        FunctionName=r.out["ApproveFunction"],
        Payload=json.dumps({"run_id": rid, "plan_hash": seen["plan_hash"], "by": by, "decision": decision,
                            "reason": reason, "viewed_items": [i.invoice_key for i in plan.items]}).encode())
    body = json.loads(resp["Payload"].read())
    if resp.get("FunctionError"):
        raise SystemExit(f"受け付けられませんでした：{body.get('errorMessage')}")
    print(f"{by} が {'承認' if decision == 'approve' else '差し戻し'}しました")
    if decision == "approve":
        if r.wait(rid, {"実行済み", WAITING}) == WAITING:
            print("承認後に計画か元データが変わっていたため、実行せずに計画を作り直しました。show でもう一度確認してください。")


def _query_all(table, **kw):
    items, resp = [], table.query(**kw)
    while True:
        items += resp["Items"]
        if "LastEvaluatedKey" not in resp:
            return items
        resp = table.query(ExclusiveStartKey=resp["LastEvaluatedKey"], **kw)


def ledger(r: Remote) -> None:
    table = r.store("-").ledger
    for kind, label in (("journals", "仕訳"), ("payments", "支払予定"), ("email_drafts", "メール下書き"), ("duplicates", "二重送付の記録")):
        rows = [json.loads(i["record"]) for i in _query_all(table, KeyConditionExpression=Key("kind").eq(kind))]
        print(f"\n{label}：{len(rows)}件")
        for x in rows:
            print("  " + x["invoice_key"] + " " + str(x.get("description") or x.get("vendor") or x.get("to") or x.get("invoice_no", ""))
                  + (f" {x['date']}" if "date" in x else "") + (f" {x['amount']:,}円" if "amount" in x else ""))


def audit(r: Remote, run_id: str | None) -> None:
    rid = r.run_id(run_id)
    items = [i for i in _scan_all(r.store(rid).audit_table) if i["run_id"] == rid]
    for i in sorted(items, key=lambda i: i["sk"]):
        print(f"{i['at']}  {i['actor']}  {i['action']}  {i['target']}  {i['detail']}")


def _scan_all(table):
    resp = table.scan()
    while True:
        yield from resp["Items"]
        if "LastEvaluatedKey" not in resp:
            return
        resp = table.scan(ExclusiveStartKey=resp["LastEvaluatedKey"])


def reset(r: Remote) -> None:
    """デモをやり直すために模擬会計を空にする。監査ログは消さない。"""
    store = r.store("-")
    n = 0
    with store.ledger.batch_writer() as w:
        for i in list(_scan_all(store.ledger)):
            w.delete_item(Key={"kind": i["kind"], "id": i["id"]})
            n += 1
    store.audit("管理者", "reset_ledger", "Ledger", {"deleted": n})
    print(f"模擬会計の{n}件を消しました（監査ログは残しています）")
