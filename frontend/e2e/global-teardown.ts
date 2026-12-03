import { rmSync } from 'node:fs';

export default function teardown() {
  for (const value of (process.env.QUESTIONAIR_E2E_PIDS || '').split(',')) {
    const pid = Number(value);
    if (pid > 0) { try { process.kill(-pid, 'SIGTERM'); } catch { /* Already exited. */ } }
  }
  const dir = process.env.QUESTIONAIR_E2E_DIR;
  if (dir) rmSync(dir, { recursive: true, force: true });
}
