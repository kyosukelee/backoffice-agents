import { UserManager, WebStorageStateStore } from 'oidc-client-ts';
import type { Api, Records, Run, RunSummary } from './types';

interface Config { authority: string; clientId: string; login: string }

export class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

/** ログインを済ませて API を返す。まだならログイン画面へ移る（その場合は返らない）。 */
export async function connect(): Promise<Api> {
  const res = await fetch('/config.json');
  if (!res.ok) throw new Error('設定ファイル（config.json）を読み込めませんでした。');
  const config = (await res.json()) as Config;
  const home = `${location.origin}/`;
  const auth = new UserManager({
    authority: config.authority, client_id: config.clientId, redirect_uri: home, response_type: 'code',
    scope: 'openid email profile', automaticSilentRenew: false,
    userStore: new WebStorageStateStore({ store: sessionStorage }), stateStore: new WebStorageStateStore({ store: sessionStorage }),
  });
  const signIn = async (): Promise<never> => {
    await auth.signinRedirect({ extraQueryParams: { lang: 'ja' } });
    return new Promise<never>(() => undefined); // ページが移るまで待つ
  };

  const query = new URLSearchParams(location.search);
  if (query.has('code') && query.has('state')) {
    try {
      await auth.signinCallback();
    } catch {
      history.replaceState(null, '', home); // 古いURLを開き直したとき
      return signIn();
    }
    history.replaceState(null, '', home);
  } else if (query.has('error')) {
    throw new Error(query.get('error_description') ?? 'ログインできませんでした。');
  }

  let renewing: Promise<string> | undefined;
  const renew = async (): Promise<string> => {
    const user = await auth.signinSilent().catch(() => null);
    return user?.id_token ?? signIn();
  };
  const token = async (): Promise<string> => {
    const user = await auth.getUser();
    if (user?.id_token && (user.expires_in ?? 0) > 60) return user.id_token;
    if (!user?.refresh_token) return signIn();
    renewing ??= renew().finally(() => { renewing = undefined; });
    return renewing;
  };
  await token();
  const user = await auth.getUser();

  const call = async <T>(method: string, path: string, body?: unknown): Promise<T> => {
    const r = await fetch(`/api${path}`, {
      method,
      headers: { authorization: `Bearer ${await token()}`, ...(body ? { 'content-type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (r.status === 401) return signIn();
    const data = (await r.json().catch(() => ({}))) as { message?: string };
    if (!r.ok) throw new ApiError(r.status, data.message ?? '通信に失敗しました。もう一度試してください。');
    return data as T;
  };
  const decision = (run: Run, body: object) =>
    call<void>('POST', `/runs/${run.run_id}/decision`, { plan_hash: run.plan_hash, ...body });

  return {
    user: String(user?.profile.name ?? user?.profile.email ?? ''),
    demo: false,
    runs: async () => (await call<{ runs: RunSummary[] }>('GET', '/runs')).runs,
    run: (id) => call<Run>('GET', `/runs/${id}`),
    start: () => call<RunSummary>('POST', '/runs'),
    approve: (run, viewed) => decision(run, { decision: 'approve', viewed_items: viewed }),
    reject: (run, reason) => decision(run, { decision: 'reject', reason }),
    invoiceUrl: async (id, key) => (await call<{ url: string }>('GET', `/runs/${id}/invoices/${key}`)).url,
    records: () => call<Records>('GET', '/records'),
    signOut: () => {
      void auth.removeUser().then(() => {
        location.href = `${config.login}/logout?client_id=${config.clientId}&logout_uri=${encodeURIComponent(home)}`;
      });
    },
  };
}
