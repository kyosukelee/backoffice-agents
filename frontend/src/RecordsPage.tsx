import { useEffect, useState } from 'react';
import { account, auditText, day, shortName, time, yen } from './describe';
import type { Api, Records, RunSummary } from './types';

export function RecordsPage({ api, latest }: { api: Api; latest?: RunSummary }) {
  const [data, setData] = useState<Records>();
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const state = latest?.state;
  useEffect(() => {
    let live = true;
    api.records().then((r) => { if (live) { setData(r); setError(''); } }, (e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [api, state]);

  if (error) return <p className="error" role="alert">{error}</p>;
  if (!data) return <p className="splash">読み込んでいます…</p>;
  const byDate = <T extends { date: string }>(rows: T[]) => [...rows].sort((a, b) => a.date.localeCompare(b.date));
  const rows = open ? data.audit : data.audit.slice(0, 20);
  return (
    <main>
      <div className="head"><div>
        <h1>実行と記録</h1>
        <p className="sub">誰が、何を根拠に、何をしたか。記録は後から直したり消したりできません。</p>
      </div></div>
      {latest?.state === 'stopped' && (
        <section className="banner warn"><div><h2>最新の計画の実行を止めました</h2><p>{latest.reason}会計には何も書き込んでいません。</p></div></section>
      )}
      <div className="split even">
        <section className="card">
          <h2>登録した仕訳</h2>
          {data.journals.length === 0 ? <p className="sub">まだありません。計画を承認すると、ここに登録されます。</p> : (
            <div className="scroll"><table className="journal">
              <thead><tr><th>日付</th><th>取引先</th><th>借方</th><th className="r">未払金</th></tr></thead>
              <tbody>{byDate(data.journals).map((j) => (
                <tr key={j.invoice_key}>
                  <td className="nowrap">{day(j.date)}</td>
                  <th scope="row">{shortName(j.description.split(' ')[0])}</th>
                  <td>{j.lines.filter((l) => l.side === 'debit').map((l, k) => <div key={k}>{l.account} <span className="num">{yen(l.amount)}</span></div>)}</td>
                  <td className="r num">{yen(j.lines.filter((l) => l.side === 'credit').reduce((s, l) => s + l.amount, 0))}</td>
                </tr>))}
              </tbody>
            </table></div>
          )}
        </section>
        <section className="card">
          <h2>これからの支払い</h2>
          {data.payments.length === 0 ? <p className="sub">まだありません。</p> : (
            <div className="scroll"><table>
              <thead><tr><th>支払日</th><th>取引先と振込先</th><th className="r">金額</th></tr></thead>
              <tbody>{byDate(data.payments).map((p) => (
                <tr key={p.invoice_key}>
                  <td className="nowrap">{day(p.date)}</td>
                  <th scope="row">{shortName(p.vendor)}{p.account && <div className="small">{account(p.account)}</div>}</th>
                  <td className="r num">{yen(p.amount)}</td>
                </tr>))}
              </tbody>
            </table></div>
          )}
        </section>
      </div>
      {data.email_drafts.length > 0 && (
        <section className="card">
          <h2>メールの下書き</h2>
          <p className="sub">送信はしていません。内容を確かめて、代表が送ってください。</p>
          {data.email_drafts.map((m) => (
            <details key={`${m.execution_id}${m.invoice_key}`}><summary>{m.to}（{m.invoice_key}）</summary><p className="mail">{m.body}</p></details>
          ))}
        </section>
      )}
      <section className="card">
        <h2>監査ログ</h2>
        <div className="scroll"><table className="audit">
          <thead><tr><th>日時</th><th>誰が</th><th>何をした</th><th>根拠・結果</th></tr></thead>
          <tbody>{rows.map((a) => {
            const t = auditText(a);
            return <tr key={a.id}><td className="nowrap num">{time(a.at, true)}</td><td>{a.actor}</td><td className={t.tone ?? ''}>{t.what}</td><td>{t.note}</td></tr>;
          })}</tbody>
        </table></div>
        {data.audit.length > rows.length && <button className="btn" onClick={() => setOpen(true)}>残り{data.audit.length - rows.length}件も表示する</button>}
      </section>
    </main>
  );
}
