import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { test } from 'node:test';
import { createControlledController, createHttpController } from './dist/useQuestionnaire.js';

const state = version => ({ id: 'a', form_id: 'f', revision: 'r', version, status: 'active', current: null, answers: {}, computed: {}, pages: [], progress: { answered: 0, visible: 0, total_known: 0 }, deadline: null, result: null });

test('controlled controller keeps state after failure and rejects overlapping mutations', async () => {
  let finish;
  const controller = createControlledController({ initialState: state(0), dispatch: () => new Promise(resolve => { finish = resolve; }) });
  let updates = 0;
  controller.subscribe(() => updates++);
  const first = controller.submit('answer', 'one');
  await assert.rejects(controller.finalize(), /already in progress/);
  finish(state(1));
  await first;
  assert.equal(controller.getState().version, 1);
  assert.equal(updates, 1);
  controller.dispose();
  await assert.rejects(controller.previous(), /disposed/);
});

test('refresh updates the version used by subsequent preview mutations', async () => {
  const server = createServer(async (req, res) => {
    res.setHeader('content-type', 'application/json');
    if (req.method === 'GET') return res.end(JSON.stringify({ state: state(4), definition: {} }));
    let body = '';
    for await (const chunk of req) body += chunk;
    const request = JSON.parse(body);
    if (request.version === 0) {
      res.statusCode = 409;
      return res.end(JSON.stringify({ error: { code: 'state_conflict' } }));
    }
    assert.equal(req.method, 'POST');
    assert.equal(request.version, 4);
    res.end(JSON.stringify(state(5)));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  try {
    const controller = createHttpController({ baseUrl: `http://127.0.0.1:${server.address().port}`, attemptId: 'a', token: 'secret', initialState: state(0), kind: 'preview' });
    await assert.rejects(controller.submit('answer', 'one'), error => error.response?.status === 409);
    assert.equal(controller.getState().version, 0);
    await controller.refresh();
    await controller.submit('answer', 'one');
    assert.equal(controller.getState().version, 5);
    controller.dispose();
  } finally {
    await new Promise(resolve => server.close(resolve));
  }
});
