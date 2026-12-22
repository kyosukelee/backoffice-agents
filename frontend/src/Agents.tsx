import { useState, type ReactNode } from 'react';
import { stepsOf } from './describe';
import { Progress } from './Progress';
import type { Run } from './types';

const ZONES = [
  { name: 'エージェントが計画を作る', rule: '読むことと、計画を書くことだけができる', cls: 'agents' },
  { name: '人が決める', rule: 'ここで必ず止まる', cls: 'human' },
  { name: '承認後に実行する', rule: '書き込めるのはここだけ', cls: 'exec' },
];

export function Agents({ run, tools }: { run: Run; tools: ReactNode }) {
  const [selected, setSelected] = useState(0);
  if (!run.plan) return <Progress run={run} tools={tools} />;
  const steps = stepsOf(run).map((s, i) => ({ ...s, i }));
  const d = steps[selected];
  return (
    <main>
      <div className="head">
        <div>
          <h1>請求書{run.plan.items.length}件が計画になるまで</h1>
          <p className="sub">担当を選ぶと、何を受け取り、どう判断し、次に何を渡したかを見られます。</p>
        </div>
        {tools}
      </div>
      <div className="zones">
        {ZONES.map((z, k) => (
          <section key={z.name} className={z.cls}>
            <div><h2>{z.name}</h2><p>{z.rule}</p></div>
            <div className="steps">
              {steps.filter((s) => s.zone === k).map((s) => (
                <button key={s.name} aria-pressed={s.i === selected} onClick={() => setSelected(s.i)}>
                  <span><span>{s.i + 1}</span><span className={s.progress === 'いま' ? 'now' : ''}>{s.progress}</span></span>
                  <b>{s.name}</b>
                </button>
              ))}
            </div>
          </section>
        ))}
      </div>
      <section className="card step" aria-live="polite">
        <div className="title"><h2>{d.title}</h2><p className="sub">{d.engine}</p></div>
        <div className="flow">
          <div><h3>受け取ったもの</h3><p>{d.input}</p></div>
          <div className="main"><h3>判断したこと</h3><p>{d.think}</p></div>
          <div><h3>渡したもの</h3><p>{d.output}</p></div>
        </div>
        <p className="cannot"><b>できないこと：</b>{d.cannot}</p>
        <div className="buttons end">
          <button className="btn" disabled={selected === 0} onClick={() => setSelected(selected - 1)}>前の担当へ</button>
          <button className="btn primary" disabled={selected === steps.length - 1} onClick={() => setSelected(selected + 1)}>次の担当へ</button>
        </div>
      </section>
    </main>
  );
}
