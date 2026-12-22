// 権限の分離が崩れていないかを、できあがる CloudFormation から確かめる。
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { App } from 'aws-cdk-lib';
import { Template } from 'aws-cdk-lib/assertions';
import { BackofficeStack } from '../lib/backoffice-stack';

for (const d of ['../.build/lambda', '../../frontend/dist']) mkdirSync(join(__dirname, d), { recursive: true });
const make = (creatorModelId: string, reviewerModelId: string) =>
  new BackofficeStack(new App(), 'T', { env: { account: '111111111111', region: 'ap-southeast-2' }, creatorModelId, reviewerModelId });
const template = Template.fromStack(make('au.anthropic.claude-haiku-4-5-20251001-v1:0', 'au.anthropic.claude-sonnet-4-6')).toJSON();

/** 役割ごとの「許可/拒否された操作 → 対象」 */
const statements = Object.entries<any>(template.Resources)
  .filter(([, r]) => r.Type === 'AWS::IAM::Policy')
  .flatMap(([id, r]) =>
    r.Properties.PolicyDocument.Statement.map((s: any) => ({
      role: id, effect: s.Effect, actions: [s.Action].flat() as string[], resource: JSON.stringify(s.Resource),
    })),
  );
const whoCan = (action: string, resource: string) =>
  [...new Set(statements.filter((s) => s.effect === 'Allow' && s.actions.includes(action) && s.resource.includes(resource))
    .map((s) => s.role.replace(/ServiceRole.*/, '')))].sort();

test('模擬会計に書けるのは実行係だけ', () => {
  assert.deepEqual(whoCan('dynamodb:PutItem', '"Ledger'), ['Executor']);
  for (const a of ['dynamodb:UpdateItem', 'dynamodb:DeleteItem', 'dynamodb:BatchWriteItem']) assert.deepEqual(whoCan(a, '"Ledger'), []);
});

test('承認を書けるのは承認の Lambda だけ', () => {
  assert.deepEqual(whoCan('dynamodb:PutItem', '"Approvals'), ['Approve']);
  assert.deepEqual(whoCan('states:SendTaskSuccess', '"Flow'), ['Approve']);
});

test('作成と審査は自分のモデルしか呼べない', () => {
  assert.deepEqual(whoCan('bedrock:InvokeModel', 'claude-haiku-4-5-20251001-v1:0'), ['Planner']);
  assert.deepEqual(whoCan('bedrock:InvokeModel', 'claude-sonnet-4-6'), ['Reviewer']);
});

test('監査ログの更新と削除は、すべての Lambda で拒否', () => {
  const denied = statements.filter((s) => s.effect === 'Deny' && s.actions.includes('dynamodb:DeleteItem') && s.resource.includes('"Audit'));
  assert.equal(denied.length, 6);
});

test('画面用の API は、計画・承認・模擬会計に書けない', () => {
  for (const t of ['"Plans', '"Approvals', '"Ledger']) for (const a of ['PutItem', 'UpdateItem', 'DeleteItem']) {
    assert.ok(!whoCan(`dynamodb:${a}`, t).includes('Web'), `${a} ${t}`);
  }
  assert.deepEqual(whoCan('states:StartExecution', '"Flow'), ['Web']);
  assert.deepEqual(whoCan('dynamodb:Query', '"Ledger'), ['Web']);
});

test('API はすべてログインが必要で、承認だけは承認の Lambda につながる', () => {
  const of = (type: string) => Object.entries<any>(template.Resources).filter(([, r]) => r.Type === type);
  const routes = of('AWS::ApiGatewayV2::Route').map(([, r]) => r.Properties);
  assert.equal(routes.length, 6);
  for (const r of routes) assert.equal(r.AuthorizationType, 'JWT', r.RouteKey);
  const integrations = Object.fromEntries(of('AWS::ApiGatewayV2::Integration').map(([id, r]) => [id, JSON.stringify(r.Properties.IntegrationUri)]));
  for (const r of routes) {
    const target = integrations[JSON.stringify(r.Target).match(/"Ref":"([^"]+)"/)![1]];
    assert.match(target, r.RouteKey.endsWith('/decision') ? /"Approve/ : /"Web/, r.RouteKey);
  }
});

test('自分でアカウントを作れない', () => {
  const pool = Object.values<any>(template.Resources).find((r) => r.Type === 'AWS::Cognito::UserPool');
  assert.equal(pool.Properties.AdminCreateUserConfig.AllowAdminCreateUserOnly, true);
});

test('ワイルドカードの操作を許可していない', () => {
  assert.equal(statements.filter((s) => s.effect === 'Allow' && s.actions.some((a: string) => a === '*' || /^(dynamodb|bedrock|states):\*$/.test(a))).length, 0);
});

test('作成と審査に同じモデルは指定できない', () => {
  assert.throws(() => make('m', 'm'), /別のモデル/);
});
