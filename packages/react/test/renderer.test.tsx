import { expect, test } from 'bun:test';
import { renderToStaticMarkup } from 'react-dom/server';
import { Questionnaire } from '../src/Questionnaire';
import { createControlledController, type PublicDefinition, type State } from '../src/useQuestionnaire';

const field = { id: 'choice', type: 'single', prompt: '<Choose>', required: true, choices: [{ value: 'a', label: 'Alpha' }] };
const definition: PublicDefinition = { schema_version: 2, id: 'sample', title: 'Sample', default_locale: 'en', fields: [field], pages: [] };
const initial: State = { id: 'attempt', form_id: 'sample', revision: 'r', version: 0, status: 'active', current: field, answers: {}, computed: {}, pages: [], progress: { answered: 0, visible: 1, total_known: 1 }, deadline: null, result: null };
const render = (state: State, locale = 'en') => renderToStaticMarkup(<Questionnaire definition={definition} locale={locale} controller={createControlledController({ initialState: state, dispatch: async () => state })} />);

test('standalone host renders accessible controls and escapes authored text', () => {
  const html = render(initial, 'fr');
  expect(html).toContain('&lt;Choose&gt;');
  expect(html).toContain('type="radio"');
  expect(html).toContain('Suivant');
  expect(html).not.toContain('<Choose>');
});

test('review and terminal feedback show labels, not raw choice values', () => {
  expect(render({ ...initial, current: null, answers: { choice: 'a' } })).toContain('Alpha');
  const html = render({ ...initial, status: 'submitted', current: null, result: { earned: 1, possible: 1, percentage: 100, passed: true, items: [{ field_id: 'choice', earned: 1, possible: 1, answers: ['a'], explanation: 'Well done' }] } });
  expect(html).toContain('Alpha');
  expect(html).toContain('Well done');
});

test('large rating ranges render a bounded numeric control', () => {
  const html = render({ ...initial, current: { id: 'rating', type: 'rating', prompt: 'Rating', required: true, constraints: { min: 1, max: 1_000_000_000 } } });
  expect(html).toContain('type="number"');
  expect(html).toContain('max="1000000000"');
  expect(html).not.toContain('type="radio"');
});
