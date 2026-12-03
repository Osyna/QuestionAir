import { defineConfig, devices } from '@playwright/test';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export default defineConfig({
  testDir: './frontend/e2e',
  outputDir: join(tmpdir(), `questionair-playwright-${process.pid}`),
  globalSetup: './frontend/e2e/global-setup.ts',
  globalTeardown: './frontend/e2e/global-teardown.ts',
  fullyParallel: false,
  workers: 1,
  timeout: 45_000,
  use: { ...devices['Desktop Chrome'], trace: 'retain-on-failure' },
  reporter: 'list',
});
