// 計画のデータを、画面に出す日本語に直す。
import type { AuditRow, BankAccount, Plan, PlanItem, Run, RunState } from './types';

export const yen = (n: number) => `${n.toLocaleString('ja-JP')}円`;
/** 「2026-12-30」→「12月30日」 */
export const day = (iso: string | null | undefined, year = false) => {
  if (!iso) return '記載なし';
  const [y, m, d] = iso.split('-').map(Number);
  return `${year ? `${y}年` : ''}${m}月${d}日`;
};
const JST = new Intl.DateTimeFormat('ja-JP', { timeZone: 'Asia/Tokyo', month: 'numeric', day: 'numeric', hour: 'numeric', minute: '2-digit' });
const JST_SEC = new Intl.DateTimeFormat('ja-JP', { timeZone: 'Asia/Tokyo', month: 'numeric', day: 'numeric', hour: 'numeric', minute: '2-digit', second: '2-digit' });
export const time = (iso: string, seconds = false) => (seconds ? JST_SEC : JST).format(new Date(iso));
/** 会社名から「株式会社」を外す（一覧は幅が狭いため） */
export const shortName = (name: string) => name.replace(/株式会社|合同会社|有限会社/g, '').trim() || name;
export const account = (a: BankAccount) => `${a.bank} ${a.branch} ${a.account_type} ${a.number}`;
export const modelName = (id: string | null | undefined) => {
  if (!id) return '';
  if (id.startsWith('offline')) return 'オフライン版（AIは使っていません）';
  const m = id.match(/claude-([a-z]+)-(\d+)-(\d{1,2})(?!\d)/);
  return m ? `Claude ${m[1][0].toUpperCase()}${m[1].slice(1)} ${m[2]}.${m[3]}` : id;
};

export const STATE: Record<RunState, string> = {
  planning: '計画を作成中', reviewing: '審査中', waiting: '承認待ち', executing: '実行中',
  done: '実行済み', stopped: '実行を停止', rejected: '差し戻し', failed: '失敗',
};
export const inProgress = (s: RunState) => s === 'planning' || s === 'reviewing' || s === 'executing';
export const canStart = (s: RunState | undefined) => !s || s === 'done' || s === 'stopped' || s === 'rejected' || s === 'failed';

const flag = (i: PlanItem, type: string) => i.flags.find((f) => f.type === type);

export const GROUPS = ['判断が必要', '登録しないもの', '登録するが、知らせたいことがあるもの', '問題のないもの'] as const;
export const groupOf = (i: PlanItem): (typeof GROUPS)[number] =>
  i.decision === 'hold' ? '判断が必要' : i.decision === 'skip' ? '登録しないもの' : i.flags.length ? '登録するが、知らせたいことがあるもの' : '問題のないもの';

const SHORT: Record<string, string> = {
  bank_account_mismatch: '振込先が登録と違う', unit_price_mismatch: '単価が契約と違う', unknown_vendor: '取引先マスタにない',
  registration_not_found: '登録番号が見つからない', extraction_inconsistent: '金額の計算が合わない', item_not_in_contract: '契約にない品目がある',
  no_contract: '照合できる契約がない', no_registration_number: '登録番号の記載がない', no_bank_account: '振込先の記載がない',
  account_holder_differs: '口座名義の書き方が違う', related_party: '代表との取引',
};
export function shortOf(i: PlanItem): string {
  if (i.decision === 'skip') return 'すでに届いた請求書と同じ';
  for (const type of Object.keys(SHORT)) if (flag(i, type)) return SHORT[type];
  const pay = i.actions.find((a) => a.type === 'schedule_payment');
  return pay ? `${day(pay.payload.date)}に支払い` : '';
}

/** 詳しい画面の先頭に出す説明 */
export function whyOf(i: PlanItem): string {
  if (flag(i, 'bank_account_mismatch')) {
    return '振込先が、登録してある口座と違います。社名や金額が正しく見えても、なりすましのおそれがあります。仕訳も支払いの予定も作っていません。';
  }
  const dup = flag(i, 'duplicate');
  if (dup) return `${dup.detail.duplicate_of}と、取引先・請求番号・金額がすべて同じです。再送されたものとして、記録だけ残します。`;
  const notes: string[] = [];
  if (i.flags.length) notes.push(...i.flags.map((f) => f.message));
  else if (i.decision === 'post') notes.push('契約の単価、振込先、登録番号、金額に問題はありません。');
  if (i.decision === 'hold') notes.push('確認が取れるまで、登録も支払いもしません。');
  for (const a of i.actions) {
    if (a.type === 'schedule_payment' && a.payload.note) notes.push(`${a.payload.note}に支払います。`);
    if (a.type === 'post_journal') for (const l of a.payload.lines) if (l.note) notes.push(`${l.account}：${l.note}。`);
  }
  return notes.join('');
}

export interface Check { what: string; result: string; ok: boolean }
export function checksOf(i: PlanItem): Check[] {
  const ok = (what: string, result: string): Check => ({ what, result, ok: true });
  const ng = (what: string, result: string): Check => ({ what, result, ok: false });
  const out: Check[] = [];
  if (flag(i, 'unknown_vendor')) out.push(ng('取引先', 'マスタにない'));
  else {
    if (flag(i, 'bank_account_mismatch')) out.push(ng('振込先の口座', '登録と違う'));
    else if (flag(i, 'account_holder_differs')) out.push(ng('振込先の口座', '名義の書き方だけ違う'));
    else if (i.extraction.bank_account) out.push(ok('振込先の口座', '登録どおり'));
    else out.push(ng('振込先の口座', i.extraction.bank_account === undefined ? '未確認' : '記載なし')); // 口座の確認を入れる前の計画には項目がない
    const dup = flag(i, 'duplicate');
    if (dup) out.push(ng('二重の請求', `${dup.detail.duplicate_of}と同じ`));
    else {
      const price = flag(i, 'unit_price_mismatch');
      if (price) out.push(ng('契約の単価', `${yen(Number(price.detail.contract_unit_price))} → ${yen(Number(price.detail.invoice_unit_price))}`));
      else if (flag(i, 'item_not_in_contract')) out.push(ng('契約の単価', '契約にない品目'));
      else if (flag(i, 'no_contract')) out.push(ng('契約の単価', '契約なし'));
      else out.push(ok('契約の単価', '一致'));
      if (flag(i, 'registration_not_found')) out.push(ng('登録番号', '見つからない'));
      else if (flag(i, 'no_registration_number')) out.push(ng('登録番号', '記載なし'));
      else out.push(ok('登録番号', '一致'));
      out.push(ok('二重の請求', 'なし'));
    }
  }
  out.push(flag(i, 'extraction_inconsistent') ? ng('金額の計算', '合わない') : ok('金額の計算', '一致'));
  if (flag(i, 'related_party')) out.push(ng('取引の相手', '代表と関係がある'));
  return out.sort((a, b) => Number(a.ok) - Number(b.ok));
}

export interface Todo { kind: string; body: string }
export function actionsOf(i: PlanItem): Todo[] {
  const out: Todo[] = [];
  const bank = flag(i, 'bank_account_mismatch');
  if (bank) {
    out.push({ kind: '代表がすること', body: `登録してある電話番号 ${bank.detail.tel ?? ''} に、口座の変更があったか確認してください。\n請求書に書かれた番号にはかけないでください。` });
    if (bank.detail.registered) out.push({ kind: '登録の口座', body: account(bank.detail.registered as BankAccount) });
  }
  for (const a of i.actions) {
    if (a.type === 'post_journal') out.push({ kind: '仕訳の登録', body: `${day(a.payload.date, true)}\n${journalText(a.payload.lines)}` });
    else if (a.type === 'schedule_payment') {
      out.push({ kind: '支払予定', body: `${day(a.payload.date, true)}　${yen(a.payload.amount)}` + (a.payload.account ? `\n振込先：${account(a.payload.account)}（登録してある口座）` : '') });
    } else if (a.type === 'draft_email') out.push({ kind: 'メールの下書き', body: `宛先：${a.payload.to}\n\n${a.payload.body}` });
    else out.push({ kind: '記録', body: '二重送付として記録します。仕訳と支払いは作りません。' });
  }
  if (!out.length) out.push({ kind: '代表がすること', body: '内容を取引先に確認してください。登録と支払いは行いません。' });
  return out;
}
export function journalText(lines: { side: string; account: string; amount: number }[]): string {
  const side = (s: string) => lines.filter((l) => l.side === s).map((l) => `${l.account} ${yen(l.amount)}`).join('、');
  return `${side('debit')} ／ ${side('credit')}`;
}

/** 請求書の中で、色を付けて知らせる品目か */
export const lineHit = (i: PlanItem, item: string) => {
  const norm = (s: string) => s.replace(/[\s※]/g, '');
  return i.flags.some((f) => (f.type === 'unit_price_mismatch' || f.type === 'item_not_in_contract') && norm(item).startsWith(norm(String(f.detail.item))));
};

// ---------------------------------------------------------------- エージェントの動き
export interface Step { zone: 0 | 1 | 2; name: string; title: string; engine: string; input: string; think: string; output: string; cannot: string; progress: '済み' | 'いま' | 'これから' }

export function stepsOf(run: Run): Step[] {
  const plan = run.plan as Plan;
  const n = plan.items.length;
  const by = (d: string) => plan.items.filter((i) => i.decision === d);
  const [post, hold, skip] = [by('post'), by('hold'), by('skip')];
  const name = (i: PlanItem) => `${shortName(i.extraction.vendor_name)}（${i.invoice_key}）`;
  const drafts = plan.items.flatMap((i) => i.actions).filter((a) => a.type === 'draft_email').length;
  const pays = plan.items.flatMap((i) => i.actions).filter((a) => a.type === 'schedule_payment');
  const mathNg = plan.items.filter((i) => flag(i, 'extraction_inconsistent')).length;
  const found = plan.items.flatMap((i) => checksOf(i).filter((c) => !c.ok && c.what !== '金額の計算').map((c) => `${name(i)}：${c.what}（${c.result}）`));
  const creator = `作成用のAI：${modelName(run.creator_model) || '記録なし'}`;
  const noWrite = '会計への書き込み、支払い、メールの送信。';
  const lines = [...new Set(post.flatMap((i) => i.actions.flatMap((a) => (a.type === 'post_journal' ? a.payload.lines.filter((l) => l.side === 'debit' && l.account !== '仮払消費税等').map((l) => `${shortName(i.extraction.vendor_name)}は${l.account}`) : []))))];
  const notes = pays.flatMap((a) => (a.payload.note ? [`${a.payload.note}（${day(a.payload.date)}）に支払う。`] : []));
  const review = plan.review;
  const s = run.state;
  const decided = s === 'executing' || s === 'done' || s === 'stopped';
  const at = (when: 'plan' | 'review' | 'approve' | 'execute'): Step['progress'] => {
    if (when === 'plan') return '済み';
    if (when === 'review') return review ? '済み' : 'いま';
    if (when === 'approve') return s === 'waiting' ? 'いま' : decided || s === 'rejected' ? '済み' : 'これから';
    return s === 'executing' ? 'いま' : s === 'done' || s === 'stopped' ? '済み' : 'これから';
  };
  const p = { zone: 0 as const, cannot: noWrite, progress: at('plan') };
  return [
    { ...p, name: '司令塔', title: '司令塔が、作業を割り振る', engine: 'プログラムで処理', input: `代表からの依頼と、届いた請求書${n}件`, think: '読み取り、法務、経理、総務の順に進める。', output: `請求書${n}件を書類読み取りへ` },
    { ...p, name: '書類読み取り', title: '書類読み取りが、請求書を項目に分ける', engine: creator, input: `請求書のPDF ${n}件`, think: '請求番号、金額、税率、登録番号、支払期限、振込先を抜き出す。\n明細の合計と請求額が合うかは、プログラムで検算する。', output: `読み取った項目。${mathNg ? `${mathNg}件は検算が合わない` : `${n}件とも検算が一致`}` },
    { ...p, name: '法務', title: '法務が、契約や登録と照らし合わせる', engine: 'プログラムで処理', input: '読み取った項目と、契約の単価表、登録してある振込先、登録事業者のリスト', think: found.join('\n') || '食い違いは見つからなかった。', output: found.length ? `気になる点${found.length}件の印を付けて経理へ` : 'そのまま経理へ' },
    { ...p, name: '経理', title: '経理が、仕訳の候補を作る', engine: creator, input: `登録してよいと判断した${post.length}件`, think: lines.length ? `${lines.join('、')}にする。` : '仕訳を作るものはなかった。', output: `仕訳の候補${post.length}件。貸借は一致` },
    { ...p, name: '総務', title: '総務が、支払予定と下書きを作る', engine: creator, input: `仕訳の候補${post.length}件と、確認が必要な${hold.length}件`, think: [...notes, drafts ? '食い違いは、相手を責めない文面で確認を頼む。' : ''].filter(Boolean).join('\n') || '支払期限の日に支払う。', output: `支払予定${pays.length}件と、確認メールの下書き${drafts}件` },
    { zone: 0, name: '審査', title: '審査が、計画を見ずに書類を読み直す', engine: `審査用のAI：${modelName(review?.reviewer_model) || '作成用とは別のモデル'}`, input: '請求書のPDFと契約、登録してある振込先。作成側の判断は渡さない', think: !review ? '書類を読み直しているところ。' : review.findings.length ? `計画と突き合わせたところ、指摘が${review.findings.length}件あった。\n${review.findings.map((f) => `${f.invoice_key ?? '全体'}：${f.message}`).join('\n')}` : `登録${post.length}件、保留${hold.length}件、登録しない${skip.length}件。\n計画と突き合わせたところ、${n}件とも同じ結論だった。`, output: review ? `「${verdict(run)}」を付けて代表へ` : 'まだ渡していない', cannot: '計画の中身の書き換え、会計への書き込み。', progress: at('review') },
    { zone: 1, name: '代表の承認', title: '代表が、計画を確認して決める', engine: '人が判断', input: `${n}件の計画と、その根拠、審査の結果`, think: s === 'rejected' ? `${run.decided_by ?? '代表'}が差し戻した。\n理由：${run.reject_reason ?? ''}` : decided ? `${run.decided_by ?? '代表'}が${run.decided_at ? `${time(run.decided_at)}に` : ''}承認した。` : '承認するか、理由を書いて差し戻すか。\n承認があるまで、処理はここで止まっている。', output: s === 'rejected' ? '何も実行しない' : '承認した計画の控え。後から書き換わると実行は止まる', cannot: '内容を開いていない計画の承認。', progress: at('approve') },
    { zone: 2, name: '実行係', title: '実行係が、承認どおりに書き込む', engine: 'プログラムで処理（AIは使わない）', input: '代表が承認した計画', think: '承認した計画と同じか、請求書が変わっていないか、\nすでに登録していないかを確かめる。', output: s === 'stopped' ? `書き込みは0件。${run.reason}` : `仕訳${post.length}件、支払予定${pays.length}件、メールの下書き${drafts}件、二重送付の記録${skip.length}件` + (s === 'done' ? '' : '（予定）'), cannot: '承認のない計画の実行。同じ請求書の二度目の登録。', progress: at('execute') },
  ];
}
export const verdict = (run: Run) => {
  const r = run.plan?.review;
  if (!r) return '';
  return r.verdict === '異議あり' ? '異議あり' : r.findings.length ? `異議なし（指摘${r.findings.length}件）` : '異議なし';
};

// ---------------------------------------------------------------- 監査ログ
const REFUSE: Record<string, string> = {
  already_executed: '同じ請求書の仕訳がすでにある', plan_hash_mismatch: '承認した後に計画が変わっていた',
  source_changed: '計画を作った後に請求書や契約が変わっていた', no_approval: '承認の記録がない',
};
export function auditText(a: AuditRow): { what: string; note: string; tone?: 'good' | 'warn' } {
  const d = a.detail as Record<string, never>;
  switch (a.action) {
    case 'start_run': return { what: '計画づくりを開始', note: '' };
    case 'create_plan': return { what: '計画を作成', note: modelName(d.model) };
    case 'review': return { what: '一次確認', note: `${d.verdict === '異議あり' ? '異議あり' : '異議なし'}・指摘${d.findings ?? 0}件・${modelName(d.model)}` };
    case 'request_approval': return { what: '代表に承認を依頼', note: '承認があるまで停止' };
    case 'approve': return { what: '計画を承認', note: `請求書${(d.viewed_items as string[] | undefined)?.length ?? 0}件を確認` };
    case 'reject': return { what: '計画を差し戻し', note: `理由：${d.reason ?? ''}`, tone: 'warn' };
    case 'post_journal': return { what: '仕訳を登録', note: a.target };
    case 'schedule_payment': return { what: '支払予定を登録', note: a.target };
    case 'draft_email': return { what: 'メールの下書きを保存', note: a.target };
    case 'record_duplicate': return { what: '二重送付を記録', note: a.target };
    case 'execute_complete': return { what: '実行を終えた', note: `仕訳${d.journals}件、支払予定${d.payments}件、メールの下書き${d.email_drafts}件、二重送付の記録${d.duplicates}件`, tone: 'good' };
    case 'refuse': return { what: '実行を止めた', note: `${REFUSE[d.reason] ?? d.reason}。書き込みは0件`, tone: 'warn' };
    case 'reset_ledger': return { what: 'デモ用に会計を空にした', note: `${d.deleted}件を削除` };
    default: return { what: a.action, note: a.target };
  }
}
