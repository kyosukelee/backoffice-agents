import { expect, test } from 'vitest';
import planJson from './testdata/plan.json';
import { actionsOf, auditText, checksOf, groupOf, lineHit, modelName, shortOf, stepsOf, time, whyOf } from './describe';
import type { Plan, Run } from './types';

const plan = planJson as unknown as Plan;
const item = (k: string) => plan.items.find((i) => i.invoice_key === k)!;
const run: Run = { run_id: 'r', started_at: '2026-12-22T20:10:00Z', state: 'waiting', reason: '', plan, plan_hash: 'h', creator_model: 'au.anthropic.claude-haiku-4-5-20251001-v1:0' };

test('偽の請求書：登録してある番号へ電話するよう促し、書き込みの予定を出さない', () => {
  const i = item('INV-06');
  expect(groupOf(i)).toBe('判断が必要');
  expect(checksOf(i)[0]).toEqual({ what: '振込先の口座', result: '登録と違う', ok: false });
  const acts = actionsOf(i);
  expect(acts.map((a) => a.kind)).toEqual(['代表がすること', '登録の口座']);
  expect(acts[0].body).toContain('000-000-0002');
  expect(acts[1].body).toBe('サンプル銀行 駅前支店 普通 0000002');
});
test('単価の違い：契約と請求の両方の値を出し、その品目だけに色を付ける', () => {
  const i = item('INV-04');
  expect(checksOf(i)[0].result).toBe('3,000円 → 3,300円');
  expect(i.extraction.lines.map((l) => lineHit(i, l.item))).toEqual([true, false]);
});
test('二重の請求は、確かめていない項目を「一致」と書かない', () => {
  expect(checksOf(item('INV-05')).map((c) => c.what)).toEqual(['二重の請求', '振込先の口座', '金額の計算']);
  expect(whyOf(item('INV-05'))).toContain('INV-01');
});
test('問題のない請求書', () => {
  expect(groupOf(item('INV-01'))).toBe('問題のないもの');
  expect(shortOf(item('INV-01'))).toBe('12月30日に支払い');
  expect(whyOf(item('INV-01'))).toContain('休業日');
});
test('名義だけの違いは、知らせるが登録の扱いは変えない', () => {
  const i = { ...item('INV-03'), flags: [{ type: 'account_holder_differs', severity: '中' as const, message: 'm', detail: {} }] };
  expect(groupOf(i)).toBe('登録するが、知らせたいことがあるもの');
  expect(checksOf(i)[0].result).toBe('名義の書き方だけ違う');
});
test('口座を読み取っていない古い計画は、「記載なし」と書かない', () => {
  const { bank_account: _, ...extraction } = item('INV-03').extraction;
  expect(checksOf({ ...item('INV-03'), extraction })[0]).toEqual({ what: '振込先の口座', result: '未確認', ok: false });
});
test('時刻は日本時間', () => expect(time('2026-12-22T20:10:52Z', true)).toBe('12/23 5:10:52'));
test('モデルの名前', () => {
  expect(modelName('au.anthropic.claude-haiku-4-5-20251001-v1:0')).toBe('Claude Haiku 4.5');
  expect(modelName('au.anthropic.claude-sonnet-4-6')).toBe('Claude Sonnet 4.6');
  expect(modelName('amazon.nova-pro-v1:0')).toBe('amazon.nova-pro-v1:0');
});
test('エージェントの動きは状態に合わせて進む', () => {
  const p = (r: Run) => stepsOf(r).map((s) => s.progress).slice(5);
  expect(p({ ...run, state: 'reviewing', plan: { ...plan, review: null } })).toEqual(['いま', 'これから', 'これから']);
  expect(p(run)).toEqual(['済み', 'いま', 'これから']);
  expect(p({ ...run, state: 'done' })).toEqual(['済み', '済み', '済み']);
  expect(p({ ...run, state: 'rejected' })).toEqual(['済み', '済み', 'これから']);
});
test('監査ログの言葉', () => {
  const row = { id: '1', at: '', run_id: 'r', actor: '実行係', action: 'refuse', target: '', detail: { reason: 'already_executed' } };
  expect(auditText(row).note).toBe('同じ請求書の仕訳がすでにある。書き込みは0件');
});
