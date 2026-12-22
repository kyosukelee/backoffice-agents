// 画面を frontend/dist に組み立てる。
import { spawnSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const frontend = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'frontend');
for (const command of ['npm ci', 'npm run build']) {
  // Windows の npm は .cmd なので、シェルを通して呼ぶ
  const r = spawnSync(command, { cwd: frontend, stdio: 'inherit', shell: true });
  if (r.status !== 0) process.exit(r.status ?? 1);
}
console.log(`画面を作りました：${join(frontend, 'dist')}`);
