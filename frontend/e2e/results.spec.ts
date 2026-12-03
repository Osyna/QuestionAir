import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { ADMIN_TOKEN, expect, test } from './fixtures';

test('filters and pages results, exports, and confirms deletion', async ({ page }) => {
  const form = { form_id: 'survey', revision: 'rev1', document: { title: 'Survey' }, state: 'published', created_at: '2026-01-01' };
  let deleted = false;
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path === '/api/v1/forms') return route.fulfill({ json: { items: [form], next_cursor: null } });
    if (path.endsWith('/analytics')) return route.fulfill({ json: { counts: { active: 1, submitted: deleted ? 0 : 1, expired: 0 }, completion_rate: deleted ? 0 : 0.5, mean_percentage: 80, score_histogram: [0, 0, 0, 0, 1], fields: { age: { responses: 1, scored: 0, correct: 0, accuracy: null } } } });
    if (path.endsWith('/exports')) return route.fulfill({ body: 'safe export', contentType: 'text/csv' });
    if (path === '/api/v1/attempts/a1' && route.request().method() === 'DELETE') { deleted = true; return route.fulfill({ status: 204 }); }
    if (path.endsWith('/results')) return route.fulfill({ json: url.searchParams.has('after') || deleted ? { items: [], next_cursor: null } : { items: [{ id: 'a1', form_id: 'survey', revision: 'rev1', status: 'submitted', answers: { age: 18 }, result: { earned: 4, possible: 5, percentage: 80, passed: true }, created_at: '2026-01-01', updated_at: '2026-01-01' }], next_cursor: 'next' } });
    return route.fulfill({ status: 404 });
  });
  await page.goto('/results');
  await page.getByLabel('Admin token').fill('x'.repeat(32));
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await page.getByLabel('Form').selectOption('survey');
  await page.getByLabel('Revision').selectOption('rev1');
  await expect(page.getByText('a1', { exact: true })).toBeVisible();
  await expect(page.getByText('50%', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Next page' }).click();
  await expect(page.getByText('No terminal attempts found.')).toBeVisible();
  await page.getByRole('button', { name: 'Previous page' }).click();
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export CSV' }).click();
  expect((await download).suggestedFilename()).toBe('responses.csv');
  const jsonl = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export JSONL' }).click();
  expect((await jsonl).suggestedFilename()).toBe('responses.jsonl');
  await page.getByRole('button', { name: 'Delete a1' }).click();
  await page.getByRole('button', { name: 'Cancel' }).click();
  await expect(page.getByText('a1', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Delete a1' }).click();
  await page.getByRole('button', { name: 'Confirm deletion' }).click();
  await expect(page.getByText('No terminal attempts found.')).toBeVisible();
});

test('reports and deletes a real submitted attempt', async ({ page, request }) => {
  const api = process.env.QUESTIONAIR_E2E_API_URL!;
  const formId = `report_${randomUUID().replaceAll('-', '')}`;
  const author = { Authorization: `Bearer ${ADMIN_TOKEN}` };
  const saved = await request.post(`${api}/api/v1/forms`, {
    headers: author,
    data: { schema_version: 2, id: formId, title: 'Reporting test', fields: [{ id: 'name', type: 'text', prompt: 'Name?' }] },
  });
  expect(saved.status()).toBe(201);
  const { revision } = await saved.json();
  const published = await request.post(`${api}/api/v1/forms/${formId}/revisions/${revision}/publication`, { headers: author });
  expect(published.status()).toBe(201);
  const created = await request.post(`${api}/api/v1/forms/${formId}/attempts`, { data: {} });
  expect(created.status()).toBe(201);
  const attempt = await created.json();
  const respondent = { Authorization: `Bearer ${attempt.token}` };
  const answered = await request.put(`${api}/api/v1/attempts/${attempt.id}/answers`, {
    headers: respondent,
    data: { version: attempt.state.version, field_id: 'name', operation: 'submit', value: '=2+2' },
  });
  expect(answered.status()).toBe(200);
  const state = await answered.json();
  const submitted = await request.post(`${api}/api/v1/attempts/${attempt.id}/submission`, { headers: respondent, data: { version: state.version } });
  expect(submitted.status()).toBe(200);

  await page.goto('/results');
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN);
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await page.getByLabel('Form').selectOption(formId);
  await page.getByLabel('Revision').selectOption(revision);
  await expect(page.getByText(attempt.id, { exact: true })).toBeVisible();
  const submittedCount = page.getByText('Submitted', { exact: true }).locator('..').locator('dd');
  await expect(submittedCount).toHaveText('1');
  const csvDownload = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export CSV' }).click();
  const csv = await csvDownload;
  expect(await readFile((await csv.path())!, 'utf8')).toContain("'=2+2");
  await page.getByRole('button', { name: `Delete ${attempt.id}` }).click();
  await page.getByRole('button', { name: 'Confirm deletion' }).click();
  await expect(page.getByText('No terminal attempts found.')).toBeVisible();
  await expect(submittedCount).toHaveText('0');
});
