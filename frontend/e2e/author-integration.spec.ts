import { test, expect, ADMIN_TOKEN } from './fixtures';

test('authors create a recipe draft and review a staged candidate against the API', async ({ page, request }) => {
  const api = process.env.QUESTIONAIR_E2E_API_URL;
  if (!api) throw new Error('Disposable API URL is required');
  const headers = { Authorization: `Bearer ${ADMIN_TOKEN}` };
  const batchesResponse = await request.get(`${api}/api/v1/generation-batches`, { headers });
  expect(batchesResponse.ok()).toBeTruthy();
  const batches = await batchesResponse.json();
  const staged = batches.items.find((batch: { state: string; candidates: { question: { question_text: string } }[] }) => batch.state === 'pending' && batch.candidates.some(candidate => candidate.question.question_text === 'Review candidate illuminance'));
  expect(staged).toBeTruthy();

  await page.goto('/bank');
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN);
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await page.getByLabel('Search questions').fill('illuminance');
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  await expect(page.getByText('Which unit measures illuminance? (1)')).toBeVisible();
  const recipeId = `recipe_${Date.now()}`;
  await page.getByLabel('Recipe ID').fill(recipeId);
  await page.getByLabel('Recipe title').fill('Illuminance practice');
  await page.getByLabel('Question count').fill('1');
  await page.getByRole('button', { name: 'Save recipe' }).click();
  await page.getByRole('button', { name: 'Create draft' }).click();
  await expect(page.getByRole('status')).toContainText('Draft created: quiz_');

  await page.getByRole('link', { name: 'Generation' }).click();
  await page.getByRole('button', { name: new RegExp(staged.id) }).click();
  await expect(page.getByLabel('Question text')).toHaveValue('Review candidate illuminance');
  await page.getByLabel('Question text').fill('Reviewed candidate illuminance');
  await page.getByRole('button', { name: 'Save candidate' }).click();
  await expect(page.getByRole('status')).toContainText('Candidate saved');
  await page.getByRole('checkbox', { name: /Select candidate/ }).check();
  await page.getByRole('button', { name: 'Accept selected' }).click();
  await expect(page.getByRole('status')).toContainText('Batch accepted');
  const search = await request.get(`${api}/api/v1/questions`, { headers, params: { q: 'Reviewed candidate illuminance' } });
  expect(search.ok()).toBeTruthy();
  expect((await search.json()).items.some((item: { question_text: string }) => item.question_text === 'Reviewed candidate illuminance')).toBeTruthy();
});
