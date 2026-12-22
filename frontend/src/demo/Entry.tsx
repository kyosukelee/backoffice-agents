import type { Root } from 'react-dom/client';
import type { Api } from '../types';
import { connectDemo } from './api';

/** 見本版の入口。本物のログインの代わりで、何も入力させない。 */
export function enter(root: Root): Promise<Api> {
  return new Promise((resolve, reject) => {
    root.render(
      <main className="entry">
        <p className="company">株式会社サンプルカンパニー</p>
        <h1>バックオフィスAIエージェント</h1>
        <p className="tag">見本版</p>
        <p>代表一人で運営する会社（一人法人）のための仕組みです。複数のAIが分担して確かめた請求書の計画を、代表として確認し、承認か差し戻しを試せます。会社も請求書もすべて架空です。</p>
        <dl>
          <div><dt>見本のアカウント</dt><dd>taro@example.com</dd></div>
          <div><dt>役割</dt><dd>代表 見本 太郎（最終承認ができる人）</dd></div>
        </dl>
        <button className="btn big primary" onClick={() => connectDemo().then(resolve, reject)}>見本の代表として入る</button>
        <p className="small">メールアドレスやパスワードの入力は要りません。操作した内容はこのブラウザの中だけで動き、保存も送信もされません。</p>
      </main>,
    );
  });
}
