import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const temp = mkdtempSync(join(tmpdir(), 'questionair-openapi-'));
try {
  const schema = join(temp, 'openapi.json');
  const generated = join(temp, 'contracts.ts');
  execFileSync(process.env.PYTHON || 'python', ['-m', 'backend.export_openapi', schema], { stdio: 'inherit' });
  execFileSync(resolve('node_modules/.bin/openapi-typescript'), [schema, '-o', generated], { stdio: 'inherit' });
  const target = resolve('packages/react/src/contracts.ts');
  const content = readFileSync(generated, 'utf8');
  if (process.argv.includes('--check')) {
    if (readFileSync(target, 'utf8') !== content) throw new Error('Generated contracts are out of date');
  } else {
    writeFileSync(target, content);
  }
} finally {
  rmSync(temp, { recursive: true, force: true });
}
