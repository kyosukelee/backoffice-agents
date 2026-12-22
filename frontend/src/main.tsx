import { createRoot } from 'react-dom/client';
import { App } from './App';
import './style.css';
import type { Api } from './types';

const root = createRoot(document.getElementById('root')!);
root.render(<p className="splash">読み込んでいます…</p>);

// 本番の組み立て（vite build）では代役を含めず、必ずログインを通す
const connecting: Promise<Api> = import.meta.env.MODE === 'production'
  ? Promise.all([import('./api'), import('@fontsource-variable/noto-sans-jp')]).then(([m]) => m.connect())
  : import('./demo/Entry').then((m) => m.enter(root));

connecting
  .then((api) => root.render(<App api={api} />))
  .catch((e: Error) => root.render(
    <div className="splash">
      <p>画面を開けませんでした。{e.message}</p>
      <button className="btn" onClick={() => location.assign(location.pathname)}>もう一度開く</button>
    </div>,
  ));
