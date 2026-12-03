import { test, expect, ADMIN_TOKEN } from './fixtures';

for (const width of [375, 1280]) {
  test(`respondent can resume and revise a conditional repeat at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/forms/intake');
    await page.getByRole('button', { name: 'Start a new attempt' }).focus();
    await page.keyboard.press('Enter');
    await expect(page.getByLabel('Nickname', { exact: false })).toBeVisible();
    await page.getByRole('button', { name: 'Remember this attempt on this device' }).click();
    await page.getByLabel('Nickname', { exact: false }).fill('Ada');
    await page.getByRole('button', { name: 'Next', exact: true }).click();
    await page.getByLabel('Age', { exact: true }).fill('25');
    await page.getByRole('button', { name: 'Next', exact: true }).click();
    await page.getByRole('radio', { name: 'Yes' }).check();
    await page.getByRole('button', { name: 'Next', exact: true }).click();
    await page.getByRole('button', { name: 'Add item' }).click();
    await page.getByLabel('Date of birth', { exact: false }).fill('1990-01-02');
    await page.getByRole('button', { name: 'Next', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Review your answers' })).toBeVisible();
    await page.reload();
    await page.getByRole('button', { name: /^Resume / }).click();
    await expect(page.getByRole('heading', { name: 'Review your answers' })).toBeVisible();
    await page.getByRole('button', { name: 'Back to questions' }).click();
    await page.getByRole('button', { name: 'Previous', exact: true }).click();
    await page.getByRole('radio', { name: 'No' }).check();
    await page.getByRole('button', { name: 'Next', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Review your answers' })).toBeVisible();
    await expect(page.getByText('1990-01-02')).toHaveCount(0);
    await page.getByRole('button', { name: 'Submit answers' }).click();
    await expect(page.getByRole('heading', { name: 'Response submitted' })).toBeVisible();
    await page.getByRole('button', { name: 'Forget', exact: true }).click();
    await page.reload();
    await expect(page.getByRole('button', { name: /^Resume / })).toHaveCount(0);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(overflow).toBe(false);
  });
}

test('failed answer preserves input and can be retried', async ({ page }) => {
  await page.goto('/forms/intake');
  await page.getByRole('button', { name: 'Start a new attempt' }).click();
  const nickname = page.getByLabel('Nickname', { exact: false });
  await nickname.fill('Unsaved answer');
  await page.route('**/api/v1/attempts/*/answers', route => route.abort('failed'), { times: 1 });
  await page.getByRole('button', { name: 'Next', exact: true }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Could not save your answer' })).toBeVisible();
  await expect(nickname).toHaveValue('Unsaved answer');
  await page.getByRole('button', { name: 'Next', exact: true }).click();
  await expect(page.getByLabel('Age', { exact: true })).toBeVisible();
});

test('retry after a lost submission response returns the committed result', async ({ page }) => {
  await page.goto('/forms/intake');
  await page.getByRole('button', { name: 'Start a new attempt' }).click();
  await page.getByRole('button', { name: 'Skip', exact: true }).click();
  await page.getByLabel('Age', { exact: true }).fill('25');
  await page.getByRole('button', { name: 'Next', exact: true }).click();
  await page.getByRole('radio', { name: 'No' }).check();
  await page.getByRole('button', { name: 'Next', exact: true }).click();
  await page.route('**/api/v1/attempts/*/submission', async route => {
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    await route.abort('failed');
  }, { times: 1 });
  await page.getByRole('button', { name: 'Submit answers' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Could not save your answer' })).toBeVisible();
  await page.getByRole('button', { name: 'Submit answers' }).click();
  await expect(page.getByRole('heading', { name: 'Response submitted' })).toBeVisible();
});

test('a stale second tab reports a version conflict and offers refresh', async ({ page, context }) => {
  await page.goto('/forms/intake');
  await page.getByRole('button', { name: 'Start a new attempt' }).click();
  await page.getByRole('button', { name: 'Remember this attempt on this device' }).click();
  const saved = await page.evaluate(() => Object.entries(sessionStorage));
  const other = await context.newPage();
  await other.goto('/forms/intake');
  await other.evaluate(entries => entries.forEach(([key, value]) => sessionStorage.setItem(key, value)), saved);
  await other.reload();
  await other.getByRole('button', { name: /^Resume / }).click();
  await page.getByLabel('Nickname', { exact: false }).fill('First tab');
  await page.getByRole('button', { name: 'Next', exact: true }).click();
  await expect(page.getByLabel('Age', { exact: true })).toBeVisible();
  await other.getByLabel('Nickname', { exact: false }).fill('Second tab');
  await other.getByRole('button', { name: 'Next', exact: true }).click();
  await expect(other.getByRole('alert').filter({ hasText: 'changed elsewhere' })).toBeVisible();
  await other.getByRole('button', { name: 'Reload attempt' }).click();
  await expect(other.getByLabel('Age', { exact: true })).toBeVisible();
});

test('navigating away aborts an in-flight attempt request', async ({ page }) => {
  let release!: () => void;
  let started!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  const intercepted = new Promise<void>(resolve => { started = resolve; });
  await page.route('**/api/v1/forms/intake/attempts', async route => {
    started();
    await pending;
    await route.continue().catch(() => undefined);
  });
  await page.goto('/forms/intake');
  await page.getByRole('button', { name: 'Start a new attempt' }).click();
  await intercepted;
  const failed = page.waitForEvent('requestfailed', { predicate: request => request.url().includes('/forms/intake/attempts') });
  await page.goto('/');
  release();
  expect((await failed).failure()?.errorText).toMatch(/abort/i);
});

test('author token is not persisted or exposed in URLs', async ({ page }) => {
  await page.goto('/builder');
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN);
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await expect(page.getByLabel('Admin token')).toHaveCount(0);
  const persisted = await page.evaluate(() => `${location.href} ${JSON.stringify(localStorage)} ${JSON.stringify(sessionStorage)}`);
  expect(persisted).not.toContain(ADMIN_TOKEN);
});
