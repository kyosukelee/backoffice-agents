// Lambda に載せる一式を .build/lambda に作る。
// Lambda(Linux・ARM)用の部品を pip に指定して取り寄せるので、Windows でも Docker なしで作れる。
import { spawnSync } from 'node:child_process';
import { cpSync, existsSync, mkdirSync, rmSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const infra = join(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(infra, '.build', 'lambda');
const src = join(infra, '..', 'backend', 'src', 'backoffice');
const arch = process.env.LAMBDA_ARCH ?? 'aarch64'; // 動作確認用に x86_64 も作れる

const python = [process.env.PYTHON, 'python', 'python3', 'py']
  .filter(Boolean)
  .find((p) => spawnSync(p, ['-m', 'pip', '--version']).status === 0);
if (!python) {
  console.error('Python と pip が見つかりません。Python 3.11 以降を入れてください。');
  process.exit(1);
}

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
const r = spawnSync(
  python,
  ['-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '--target', out,
    '--platform', `manylinux2014_${arch}`, '--platform', `manylinux_2_28_${arch}`,
    '--implementation', 'cp', '--python-version', '3.13', '--only-binary=:all:',
    '-r', join(infra, 'lambda-requirements.txt')],
  { stdio: 'inherit' },
);
if (r.status !== 0) process.exit(r.status ?? 1);

cpSync(src, join(out, 'backoffice'), { recursive: true, filter: (p) => !p.includes('__pycache__') });
if (!existsSync(join(out, 'backoffice', 'rules', 'rules.json'))) {
  console.error('backoffice のコードをコピーできませんでした。');
  process.exit(1);
}
console.log(`Lambda 用の一式を作りました：${out}`);
