import { useCallback, useEffect, useRef, useState } from 'react';
import { Agents } from './Agents';
import { Approval } from './Approval';
import { canStart, inProgress, STATE, time } from './describe';
import { RecordsPage } from './RecordsPage';
import type { Api, Run, RunSummary } from './types';

const PAGES = { '': '承認', agents: 'エージェントの動き', records: '実行と記録' } as const;
type Page = keyof typeof PAGES;
const pageNow = (): Page => {
  const p = location.hash.replace(/^#\/?/, '');
  return p in PAGES ? (p as Page) : '';
};

export function App({ api }: { api: Api }) {
  const [page, setPage] = useState<Page>(pageNow);
  const [runs, setRuns] = useState<RunSummary[]>();
  const [picked, setPicked] = useState<string>();
  const [run, setRun] = useState<Run>();
  const [error, setError] = useState('');
  const [starting, setStarting] = useState(false);
  const [seen, setSeen] = useState<{ hash?: string; keys: string[] }>({ keys: [] });

  useEffect(() => {
    const on = () => { setPage(pageNow()); window.scrollTo(0, 0); };
    addEventListener('hashchange', on);
    return () => removeEventListener('hashchange', on);
  }, []);
  useEffect(() => { document.title = `${PAGES[page]} | バックオフィスAIエージェント`; }, [page]);

  const id = picked ?? runs?.[0]?.run_id;
  const wanted = useRef(id);
  wanted.current = id;

  const refresh = useCallback(async () => {
    try {
      const list = await api.runs();
      const target = wanted.current ?? list[0]?.run_id;
      const next = target ? await api.run(target) : undefined;
      if (wanted.current && wanted.current !== target) return; // 待っている間に別の計画が選ばれた
      // 始めた直後は、一覧にまだ出てこないことがある
      setRuns(next && !list.some((r) => r.run_id === next.run_id) ? [next, ...list] : list);
      setRun(next);
      setError('');
    } catch (e) {
      setError((e as Error).message);
    }
  }, [api]);

  useEffect(() => { void refresh(); }, [refresh, id]);
  const state = run?.state;
  useEffect(() => {
    if (!state || (!inProgress(state) && state !== 'waiting')) return;
    const timer = setInterval(() => { if (!document.hidden) void refresh(); }, inProgress(state) ? 3000 : 20000);
    return () => clearInterval(timer);
  }, [state, refresh]);

  const start = async () => {
    setStarting(true);
    try {
      const made = await api.start();
      wanted.current = made.run_id;
      setRuns((list) => [made, ...(list ?? [])]);
      setPicked(made.run_id);
      setRun({ ...made });
      setError('');
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setStarting(false);
    }
  };
  const act = async (fn: () => Promise<void>) => {
    try {
      await fn();
      await refresh();
    } catch (e) {
      await refresh();
      setError((e as Error).message);
    }
  };

  // 計画の中身が変わったら、確認済みの印は付け直す
  const viewed = run?.plan_hash && seen.hash === run.plan_hash ? seen.keys : [];
  const view = useCallback((key: string) => {
    const hash = run?.plan_hash;
    setSeen((s) => (s.hash !== hash ? { hash, keys: [key] } : s.keys.includes(key) ? s : { hash, keys: [...s.keys, key] }));
  }, [run?.plan_hash]);

  const latest = runs?.[0]?.state;
  const startButton = canStart(latest) && (
    <button className="btn" onClick={() => void start()} disabled={starting}>{starting ? '開始しています…' : '新しく計画を作る'}</button>
  );
  const picker = runs && runs.length > 1 && (
    <label className="picker">
      <span>計画</span>
      <select value={id} onChange={(e) => { setPicked(e.target.value); setError(''); }}>
        {runs.map((r, i) => <option key={r.run_id} value={r.run_id}>{time(r.started_at)}{i === 0 ? '（最新）' : ''} {STATE[r.state]}</option>)}
      </select>
    </label>
  );
  const tools = <div className="tools">{picker}{startButton}</div>;
  const shown = run?.run_id === id ? run : undefined;

  return (
    <div className="app">
      <header className="top">
        <div className="company">株式会社サンプルカンパニー</div>
        <nav aria-label="メニュー">
          {(Object.keys(PAGES) as Page[]).map((p) => (
            <a key={p} href={`#/${p}`} aria-current={p === page ? 'page' : undefined}>{PAGES[p]}</a>
          ))}
        </nav>
        <div className="who">代表 {api.user}<button onClick={api.signOut}>{api.demo ? '最初に戻す' : 'ログアウト'}</button></div>
      </header>
      {api.demo && <p className="demo"><b>見本版</b>記録しておいた計画で動いています。操作した内容は保存も送信もされません。</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {page === 'records' ? <RecordsPage api={api} latest={runs?.[0]} />
        : !runs ? !error && <p className="splash">読み込んでいます…</p>
          : !runs.length ? (
            <main className="empty">
              <h1>まだ計画がありません</h1>
              <p>「新しく計画を作る」を押すと、エージェントが届いた請求書を読み、登録と支払いの計画を作ります。</p>
              {startButton}
            </main>
          )
            : !shown ? !error && <p className="splash">読み込んでいます…</p>
              : page === 'agents' ? <Agents key={shown.run_id} run={shown} tools={tools} />
                : <Approval key={`${shown.run_id}${shown.plan_hash}`} api={api} run={shown} tools={tools} viewed={viewed} onView={view}
                    onApprove={() => act(() => api.approve(shown, viewed))} onReject={(reason) => act(() => api.reject(shown, reason))} />}
    </div>
  );
}
