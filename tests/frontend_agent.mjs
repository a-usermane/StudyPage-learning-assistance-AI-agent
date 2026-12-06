import {test} from 'node:test';
import assert from 'node:assert/strict';
import {runAgent, parseSSE} from '../frontend/services/client.js';
import {AgentRunController} from '../frontend/services/agent-run.js';

test('SSE frames and split UTF-8 chunks yield final answer and source', async () => {
  assert.equal(parseSSE('event: delta\ndata: {"text":"你好"}').data.text,'你好');
  const old = globalThis.fetch, events = [];
  const encoded = new TextEncoder().encode('event: start\ndata: {"run_id":"r","mode":"live"}\n\nevent: delta\ndata: {"text":"你好"}\n\nevent: done\ndata: {"content":"你好","mode":"live","citations":[]}\n\n');
  globalThis.fetch = async () => new Response(new ReadableStream({start(controller) {
    for (let i=0;i<encoded.length;i+=7) controller.enqueue(encoded.slice(i,i+7)); controller.close();
  }}));
  try {
    const result = await runAgent('course',{question:'x'},{onEvent:e=>events.push(e)});
    assert.equal(result.content,'你好'); assert.equal(events.length,3);
  } finally { globalThis.fetch=old; }
});

test('stream failures do not become a successful demo reply', async () => {
  const old = globalThis.fetch;
  globalThis.fetch = async path => path.endsWith('/cancel') ? new Response('{}') : new Response('event: start\ndata: {"run_id":"r"}\n\nevent: error\ndata: {"detail":"连接失败"}\n\n');
  try { await assert.rejects(runAgent('course',{}),/连接失败/); }
  finally { globalThis.fetch=old; }
});

test('shared controller cancels stale runs and fixes source at send time', async () => {
  const pending = [], events = [];
  const controller = new AgentRunController((course, payload, transport) =>
    new Promise(resolve => pending.push({course, payload, transport, resolve})));
  const source = {document_id: 'old-file', page_start: 3, page_end: 4};
  const first = controller.start('old-course', source, {action: 'ask'}, event => events.push(event));
  const aborted = assert.rejects(first.result, {name: 'AbortError'});
  source.page_start = 9;
  await Promise.resolve();
  assert.equal(pending[0].payload.source.page_start, 3);
  const second = controller.start('new-course', null, {action: 'ask'}, event => events.push(event));
  await Promise.resolve();
  assert.equal(pending[0].transport.signal.aborted, true);
  pending[0].transport.onEvent('stale event');
  pending[0].resolve('stale reply');
  await aborted;
  assert.equal(controller.finish(first), false);
  assert.equal(controller.busy, true);
  assert.deepEqual(pending[1].payload, {action: 'ask'});
  pending[1].transport.onEvent('current event');
  pending[1].resolve('current reply');
  assert.equal(await second.result, 'current reply');
  assert.deepEqual(events, ['current event']);
  assert.equal(controller.finish(second), true);
  assert.equal(controller.busy, false);
});
