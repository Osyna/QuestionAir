import { test, expect, ADMIN_TOKEN } from './fixtures';

test('a stale candidate edit preserves input until the author reloads', async ({ page }) => {
  const question = { subject: 'Math', keywords: [], question_id: 'q1', question_text: 'Server version', question_type: 'single', choices: { A: 'One' }, answers: ['A'], source_file: '', created_at: '' };
  const batch = { id: 'batch-1', state: 'pending', version: 1, metadata: { model: 'test', language: 'en', count: 1 }, candidates: [{ id: 'c1', state: 'pending', question }] };
  await page.route('**/api/v1/forms?limit=1', route => route.fulfill({ json: { items: [], next_cursor: null } }));
  await page.route('**/api/v1/generation-batches**', route => {
    if (route.request().method() === 'PATCH') return route.fulfill({ status: 409, json: { error: { code: 'state_conflict', message: 'Conflict', path: null } } });
    return route.fulfill({ json: new URL(route.request().url()).pathname.endsWith('generation-batches') ? { items: [batch], next_cursor: null } : batch });
  });
  await page.goto('/generation');
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN);
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await page.getByRole('button', { name: /batch-1/ }).click();
  await page.getByLabel('Question text').fill('Unsaved edit');
  await page.getByRole('button', { name: 'Reject candidate' }).click();
  await expect(page.getByRole('main').getByRole('alert')).toContainText('changed elsewhere');
  await expect(page.getByLabel('Question text')).toHaveValue('Unsaved edit');
  await page.getByRole('button', { name: 'Reload batch' }).click();
  await expect(page.getByLabel('Question text')).toHaveValue('Server version');
});
