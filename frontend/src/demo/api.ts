// 見本版と手元の確認用の代役。AWSにはつながず、記録しておいた計画（public-demo/plan.json）を使う。
// 承認・実行・監査ログは、このブラウザの中だけで再現する。
import type { Action, Api, AuditRow, Plan, Records, Run, RunState, RunSummary } from '../types';

const HASH = 'demo';
const wait = (ms = 250) => new Promise((r) => setTimeout(r, ms));

export async function connectDemo(): Promise<Api> {
  const res = await fetch('./plan.json');
  if (!res.ok) throw new Error('見本の計画を読み込めませんでした。');
  const plan = (await res.json()) as Plan;
  const reviewer = plan.review!.reviewer_model;
  // 計画のファイルには作成側のモデル名が入っていないので、既定のモデルを書く
  const creator = reviewer.startsWith('offline') ? 'offline-creator' : 'au.anthropic.claude-haiku-4-5-20251001-v1:0';
  const user = '見本 太郎';
  const runs: Run[] = [];
  const rec: Records = { journals: [], payments: [], email_drafts: [], duplicates: [], audit: [] };
  let n = 0;
  const log = (run: Run, actor: string, action: string, detail: AuditRow['detail'] = {}, target = plan.plan_id) =>
    rec.audit.unshift({ id: String(++n), at: new Date().toISOString(), run_id: run.run_id, actor, action, target, detail });
  const set = (run: Run, state: RunState, more: Partial<Run> = {}) => Object.assign(run, { state }, more);

  const ready = (run: Run) => {
    log(run, '作成エージェント', 'create_plan', { model: creator });
    log(run, '審査エージェント', 'review', { verdict: plan.review!.verdict, findings: plan.review!.findings.length, model: reviewer });
    log(run, '司令塔', 'request_approval');
    set(run, 'waiting', { plan, plan_hash: HASH, creator_model: creator });
  };
  const create = (): Run => {
    const run: Run = { run_id: `demo-${++n}`, started_at: new Date().toISOString(), state: 'planning', reason: '' };
    runs.unshift(run);
    return run;
  };
  const execute = (run: Run) => {
    if (rec.journals.length > 0) {
      log(run, '実行係', 'refuse', { reason: 'already_executed' });
      set(run, 'stopped', { reason: 'この計画はすでに実行済みか、同じ請求書の仕訳がすでに登録されています。' });
      return;
    }
    const kinds = { post_journal: 'journals', schedule_payment: 'payments', draft_email: 'email_drafts', record_duplicate: 'duplicates' } as const;
    for (const i of plan.items) {
      for (const a of i.actions as Action[]) {
        (rec[kinds[a.type]] as unknown[]).push({ ...a.payload, invoice_key: i.invoice_key, execution_id: 'demo' });
        log(run, '実行係', a.type, {}, i.invoice_key);
      }
    }
    log(run, '実行係', 'execute_complete', {
      journals: rec.journals.length, payments: rec.payments.length, email_drafts: rec.email_drafts.length, duplicates: rec.duplicates.length,
    });
    set(run, 'done');
  };
  ready(create());

  const find = (id: string) => {
    const run = runs.find((r) => r.run_id === id);
    if (!run) throw new Error('計画が見つかりません。');
    return run;
  };
  return {
    user, demo: true,
    runs: async () => { await wait(); return runs.map(({ run_id, started_at, state, reason }): RunSummary => ({ run_id, started_at, state, reason })); },
    run: async (id) => { await wait(); return { ...find(id) }; },
    start: async () => {
      const run = create();
      log(run, user, 'start_run', {}, run.run_id);
      setTimeout(() => set(run, 'reviewing', { plan: { ...plan, review: null }, plan_hash: HASH, creator_model: creator }), 2500);
      setTimeout(() => ready(run), 5000);
      return { ...run };
    },
    approve: async (r, viewed) => {
      await wait();
      const run = find(r.run_id);
      log(run, user, 'approve', { viewed_items: viewed, review_verdict: plan.review!.verdict });
      set(run, 'executing', { decided_by: user, decided_at: new Date().toISOString() });
      setTimeout(() => execute(run), 1500);
    },
    reject: async (r, reason) => {
      await wait();
      const run = find(r.run_id);
      log(run, user, 'reject', { reason });
      set(run, 'rejected', { decided_by: user, decided_at: new Date().toISOString(), reject_reason: reason });
    },
    invoiceUrl: async (_run, key) => new URL(`./invoices/${key}.pdf`, location.href).href,
    records: async () => { await wait(); return structuredClone(rec); },
    signOut: () => { location.hash = ''; location.reload(); },
  };
}
