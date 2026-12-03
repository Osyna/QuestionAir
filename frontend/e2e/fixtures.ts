import { test as base, expect } from '@playwright/test';
export { ADMIN_TOKEN } from './constants';

export const test = base.extend({
  baseURL: async ({ }, provideFixture) => { await provideFixture(process.env.QUESTIONAIR_E2E_WEB_URL); },
});
export { expect };
