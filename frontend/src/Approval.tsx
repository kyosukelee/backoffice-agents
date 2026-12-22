import { useEffect, useRef, useState, type ReactNode } from 'react';
import { account, actionsOf, checksOf, day, GROUPS, groupOf, lineHit, shortName, shortOf, time, verdict, whyOf, yen } from './describe';
import { Progress } from './Progress';
import type { Api, Decision, PlanItem, Run } from './types';

const DECISION: Record<Decision, string> = { post: '登録する', hold: '保留する', skip: '登録しない' };

interface Props {
  api: Api; run: Run; tools: ReactNode; viewed: string[]; onView: (key: string) => void;
  onApprove: () => Promise<void>; onReject: (reason: string) => Promise<void>;
}

export function Approval({ api, run, tools, viewed, onView, onApprove, onReject }: Props) {
  const items = run.plan?.items ?? [];
  const groups = GROUPS.map((name) => ({ name, items: items.filter((i) => groupOf(i) === name) })).filter((g) => g.items.length);
  // 疑わしいものを先頭に出す
  for (const g of groups) g.items.sort((a, b) => Number(isFraud(b)) - Number(isFraud(a)));
  const first = groups[0]?.items[0]?.invoice_key;
  const [selected, setSelected] = useState(first);
  const [busy, setBusy] = useState(false);
  const detail = useRef<HTMLElement>(null);
  const current = items.find((i) => i.invoice_key === selected) ?? groups[0]?.items[0];
  const waiting = run.state === 'waiting';

  useEffect(() => { if (waiting && current) onView(current.invoice_key); }, [waiting, current, onView]);
  if (!run.plan || !current || !run.plan.review) return <Progress run={run} tools={tools} />;

  const n = items.length;
  const seen = items.filter((i) => viewed.includes(i.invoice_key)).length;
  const all = seen === n;
  const submit = async (fn: () => Promise<void>) => {
    setBusy(true);
    try { await fn(); } finally { setBusy(false); }
  };
  const pick = (key: string) => {
    setSelected(key);
    // 狭い画面では一覧の下に出るので、そこまで動かす
    if (window.innerWidth < 900) requestAnimationFrame(() => detail.current?.scrollIntoView({ block: 'start' }));
  };

  return (
    <>
      <main>
        <div className="head">
          <div>
            <h1>{waiting ? `請求書${n}件の計画を確認してください` : `請求書${n}件の計画`}</h1>
            <p className="sub">
              {waiting ? '承認するまで、会計にも取引先にも何も送られません。' : `${time(run.started_at)}に作り始めた計画です。`}
              <span className="review">一次確認：<strong className={run.plan.review.verdict === '異議あり' ? 'warn' : 'good'}>{verdict(run)}</strong>（審査エージェント）</span>
            </p>
          </div>
          {tools}
        </div>
        <Result run={run} />
        <div className="split">
          <section aria-label="請求書の一覧" className="list">
            {groups.map((g) => (
              <div key={g.name}>
                <h2>{g.name}</h2>
                {g.items.map((i) => (
                  <button key={i.invoice_key} aria-pressed={i === current} onClick={() => pick(i.invoice_key)}>
                    <span><b>{shortName(i.extraction.vendor_name)}</b><span className="num">{yen(i.extraction.total_incl_tax)}</span></span>
                    <span className="small"><span>{shortOf(i)}</span>
                      {waiting && <span className={viewed.includes(i.invoice_key) ? 'good' : ''}>{viewed.includes(i.invoice_key) ? '確認済み' : '未確認'}</span>}</span>
                  </button>
                ))}
              </div>
            ))}
          </section>
          <Detail ref={detail} key={current.invoice_key} api={api} run={run} item={current} />
        </div>
      </main>
      {waiting && (
        <DecisionBar seen={seen} total={n} all={all} busy={busy} objection={run.plan.review.verdict === '異議あり'}
          onApprove={() => submit(onApprove)} onReject={(r) => submit(() => onReject(r))} />
      )}
    </>
  );
}

const isFraud = (i: PlanItem) => i.flags.some((f) => f.type === 'bank_account_mismatch');

function Result({ run }: { run: Run }) {
  const count = (type: string) => run.plan!.items.flatMap((i) => i.actions).filter((a) => a.type === type).length;
  const box = (tone: string, title: string, body: ReactNode, link = false) => (
    <section className={`banner ${tone}`} role="status">
      <div><h2>{title}</h2><p>{body}</p></div>
      {link && <a href="#/records">記録を見る</a>}
    </section>
  );
  switch (run.state) {
    case 'executing': return box('info', '承認した計画を実行しています', '終わると、この画面が切り替わります。');
    case 'done': return box('good', '承認した計画を実行しました', `仕訳${count('post_journal')}件と支払予定${count('schedule_payment')}件を登録し、確認メールの下書きを${count('draft_email')}件作りました。`, true);
    case 'stopped': return box('warn', '実行を止めました', `${run.reason}会計には何も書き込んでいません。`, true);
    case 'rejected': return box('warn', '計画を差し戻しました', <>何も実行していません。理由：{run.reject_reason || '記録なし'}</>, true);
    case 'failed': return box('warn', '途中で止まりました', run.reason);
    default: return null;
  }
}

function Detail({ api, run, item, ref }: { api: Api; run: Run; item: PlanItem; ref: React.Ref<HTMLElement> }) {
  const [error, setError] = useState('');
  const ex = item.extraction;
  const bankHit = isFraud(item);
  const findings = run.plan!.review!.findings.filter((f) => f.invoice_key === item.invoice_key);
  const title = item.actions.length === 0 ? 'この請求書への対応'
    : run.state === 'done' ? '承認されて行ったこと' : run.state === 'waiting' || run.state === 'executing' ? '承認すると行うこと' : '計画していたこと（行っていません）';
  const openPdf = async () => {
    setError('');
    const tab = window.open('', '_blank'); // 通信の後に開くと、ブラウザに止められるため先に開く
    try {
      const url = await api.invoiceUrl(run.run_id, item.invoice_key);
      if (tab) { tab.opener = null; tab.location.href = url; } else setError('新しいタブを開けませんでした。ポップアップの許可を確認してください。');
    } catch (e) {
      tab?.close();
      setError((e as Error).message);
    }
  };
  return (
    <section ref={ref} aria-label="計画の内容" className="card detail">
      <div className="title">
        <div>
          <h2>{shortName(ex.vendor_name)}　{yen(ex.total_incl_tax)}</h2>
          <p className="sub">請求番号 {ex.invoice_no}{ex.period ? `・${ex.period}` : ''}・支払期限 {day(ex.due_date)}</p>
        </div>
        <div className={`decision ${item.decision}`}>{DECISION[item.decision]}</div>
      </div>
      <p className="why">{whyOf(item)}</p>
      {findings.length > 0 && (
        <div className="finding"><b>審査エージェントの指摘</b>{findings.map((f, k) => <p key={k}>{f.message}</p>)}</div>
      )}
      <div className="cols">
        <div>
          <div className="h3row"><h3>届いた請求書</h3><button className="link" onClick={() => void openPdf()}>PDFを開く</button></div>
          {error && <p className="warn small" role="alert">{error}</p>}
          <div className="paper">
            <div className="ptitle">請求書</div>
            <div className="prow"><span>{ex.vendor_name}</span><span>{ex.invoice_no}</span></div>
            <div>
              {ex.lines.map((l, k) => (
                <div key={k} className={`pline ${lineHit(item, l.item) ? 'hit' : ''}`}>
                  <span>{l.item}</span><span className="num">{l.qty === 1 ? yen(l.amount) : `${l.qty} × ${yen(l.unit_price)}`}</span>
                </div>
              ))}
              <div className="pline total"><span>合計（税込）</span><span className="num">{yen(ex.total_incl_tax)}</span></div>
            </div>
            <div className={`pbank ${bankHit ? 'hit' : ''}`}>お振込先：{ex.bank_account ? account(ex.bank_account) : ex.bank_account === undefined ? '読み取っていません' : '記載なし'}</div>
          </div>
        </div>
        <div>
          <div className="h3row"><h3>照らし合わせた結果</h3></div>
          <dl className="checks">
            {checksOf(item).map((c) => <div key={c.what}><dt>{c.what}</dt><dd className={c.ok ? 'good' : 'warn'}>{c.result}</dd></div>)}
          </dl>
        </div>
      </div>
      <div>
        <h3>{title}</h3>
        <dl className="acts">{actionsOf(item).map((a, k) => <div key={k}><dt>{a.kind}</dt><dd>{a.body}</dd></div>)}</dl>
      </div>
    </section>
  );
}

function DecisionBar({ seen, total, all, busy, objection, onApprove, onReject }: {
  seen: number; total: number; all: boolean; busy: boolean; objection: boolean; onApprove: () => void; onReject: (reason: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [reason, setReason] = useState('');
  const hint = !all ? 'すべて開くと承認できます。' : objection ? '審査エージェントの指摘を確かめてから決めてください。' : '内容に問題がなければ承認してください。';
  return (
    <div className="decide">
      <div>
        <div><strong>{total}件中{seen}件を確認済み</strong><span>{hint}</span></div>
        <div className="buttons">
          <button className="btn big" disabled={busy} onClick={() => dialog.current?.showModal()}>理由を書いて差し戻す</button>
          <button className="btn big primary" disabled={!all || busy} onClick={onApprove}>{busy ? '送っています…' : '承認して実行する'}</button>
        </div>
      </div>
      <dialog ref={dialog} aria-labelledby="reject-title">
        <form onSubmit={(e) => { e.preventDefault(); dialog.current?.close(); onReject(reason.trim()); }}>
          <h2 id="reject-title">計画を差し戻す</h2>
          <label htmlFor="reason">差し戻す理由。監査ログに残ります。</label>
          <textarea id="reason" rows={4} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
          <div className="buttons">
            <button type="button" className="btn" onClick={() => dialog.current?.close()}>やめる</button>
            <button className="btn primary" disabled={!reason.trim()}>差し戻す</button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
