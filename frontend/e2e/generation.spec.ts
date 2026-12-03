import { test, expect, ADMIN_TOKEN } from './fixtures';

test('reviews candidates and accepts a selection', async ({ page }) => {
  const question = { subject: 'Math', keywords: [], question_id: 'q1', question_text: 'Original', question_type: 'single', choices: { A: 'One', B: 'Two' }, answers: ['A'], source_file: '', created_at: '' };
  let batch = { id: 'batch-1', state: 'pending', version: 0, metadata: { model: 'test', language: 'en', count: 1 }, candidates: [{ id: 'candidate-1', state: 'pending', question, fingerprint: 'x' }] };
  await page.route('**/api/v1/forms?limit=1', route => route.fulfill({ json: { items: [], next_cursor: null } }));
  await page.route('**/api/v1/generation-batches**', route => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/acceptance')) {
      batch = { ...batch, state: 'accepted', version: batch.version + 1 };
      return route.fulfill({ json: batch });
    }
    if (route.request().method() === 'PATCH') {
      const body = route.request().postDataJSON();
      batch = { ...batch, version: batch.version + 1, candidates: [{ ...batch.candidates[0], question: body.question, state: body.state }] };
      return route.fulfill({ json: batch });
    }
    return route.fulfill({ json: url.pathname.endsWith('generation-batches') ? { items: [batch], next_cursor: null } : batch });
  });
  await page.goto('/generation');
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN);
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await page.getByRole('button', { name: /batch-1/ }).click();
  await page.getByLabel('Question text').fill('Edited question');
  await page.getByRole('button', { name: 'Save candidate' }).click();
  await page.getByLabel('Select candidate q1').check();
  await page.getByRole('button', { name: 'Accept selected' }).click();
  await expect(page.getByText('Batch accepted')).toBeVisible();
});
