import type { ReactNode } from 'react';
import type { Run } from './types';

/** 計画ができるまでの待ち画面 */
export function Progress({ run, tools }: { run: Run; tools: ReactNode }) {
  const failed = run.state === 'failed';
  return (
    <main className="empty">
      <h1>{failed ? '計画を作れませんでした' : 'エージェントが計画を作っています'}</h1>
      <p>{failed ? run.reason : `請求書を読み、契約や登録と照らし合わせています。${import.meta.env.MODE === 'production' ? '1〜2分ほどかかります。' : '見本版では数秒で終わります。'}この画面は自動で切り替わります。`}</p>
      {!failed && <div className="bar" role="progressbar" aria-label="計画を作成中" />}
      {tools}
    </main>
  );
}
