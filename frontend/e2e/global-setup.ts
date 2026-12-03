import { spawn, spawnSync, type ChildProcess } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { ADMIN_TOKEN } from './constants';

async function port(): Promise<number> {
  const server = createServer();
  await new Promise<void>((resolve, reject) => server.once('error', reject).listen(0, '127.0.0.1', resolve));
  const address = server.address();
  if (!address || typeof address === 'string') throw new Error('Could not allocate a test port');
  await new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
  return address.port;
}

function start(command: string, args: string[], env: NodeJS.ProcessEnv): ChildProcess {
  return spawn(command, args, { cwd: process.cwd(), env, detached: true, stdio: 'inherit' });
}

async function ready(url: string, child: ChildProcess): Promise<void> {
  const deadline = Date.now() + 120_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null || child.signalCode !== null) throw new Error(`Test server exited before ${url} became ready`);
    try { if ((await fetch(url)).ok) return; } catch { /* Server has not started yet. */ }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

export default async function setup() {
  const dir = mkdtempSync(join(tmpdir(), 'questionair-e2e-'));
  const children: ChildProcess[] = [];
  try {
    const apiPort = await port();
    let webPort = await port();
    while (webPort === apiPort) webPort = await port();
    const api = `http://127.0.0.1:${apiPort}`;
    const web = `http://127.0.0.1:${webPort}`;
    const db = join(dir, 'test.sqlite');
    const python = process.env.PYTHON || 'python3';
    const seed = spawnSync(python, ['frontend/e2e/seed.py', db], { cwd: process.cwd(), env: { ...process.env, PYTHONPATH: process.cwd() }, stdio: 'inherit' });
    if (seed.status !== 0) throw new Error('Failed to seed disposable database');
    const build = spawnSync('npm', ['run', 'build', '-w', '@questionair/react'], { cwd: process.cwd(), stdio: 'inherit' });
    if (build.status !== 0) throw new Error('Failed to build React package');
    const backend = start(python, ['-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', String(apiPort)], { ...process.env, QUESTIONAIR_DB: db, QUESTIONAIR_ADMIN_TOKEN: ADMIN_TOKEN, QUESTIONAIR_ORIGINS: web, QUESTIONAIR_ENABLE_LEGACY_API: '0' });
    children.push(backend);
    await ready(`${api}/health/live`, backend);
    const frontend = start('npm', ['run', 'dev', '-w', 'frontend', '--', '--hostname', '127.0.0.1', '--port', String(webPort)], { ...process.env, NEXT_PUBLIC_API_BASE_URL: api });
    children.push(frontend);
    await ready(web, frontend);
    process.env.QUESTIONAIR_E2E_API_URL = api;
    process.env.QUESTIONAIR_E2E_WEB_URL = web;
    process.env.QUESTIONAIR_E2E_DIR = dir;
    process.env.QUESTIONAIR_E2E_PIDS = children.map(child => child.pid).join(',');
  } catch (error) {
    for (const child of children) if (child.pid) { try { process.kill(-child.pid, 'SIGTERM'); } catch { /* Already exited. */ } }
    rmSync(dir, { recursive: true, force: true });
    throw error;
  }
}
