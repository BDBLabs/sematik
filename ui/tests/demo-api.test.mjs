/*
AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free)
AI-Provider: opencode
AI-Tool: OpenCode
AI-Role: Author
*/
import test from 'node:test';
import assert from 'node:assert/strict';
import {build} from 'esbuild';
const built=await build({entryPoints:['src/api.ts'],bundle:true,format:'esm',platform:'node',write:false,define:{'import.meta.env.DEV':'false'}});
const api=await import('data:text/javascript;base64,'+Buffer.from(built.outputFiles[0].text).toString('base64'));

function installFetch() {
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({url, init});
    return {ok: true, json: async () => ({approval: 'demo-unverified'})};
  };
  return calls;
}

const mapping = {source_artifact: 'SRC', canonical_concept: 'Example.Concept'};
const steps = [{op: 'copy', args: {from: 'a', to: 'b'}}];

test('demo compile calls the explicitly unverified demo routes', async () => {
  const calls = installFetch();
  await api.demoCompilePlan(mapping, steps);
  await api.demoCompileSql(mapping, steps, 'source_table', 'sqlite');
  assert.equal(calls[0].url, '/api/v1/demo/compile');
  assert.equal(calls[1].url, '/api/v1/demo/compile-sql');
  assert.deepEqual(JSON.parse(calls[1].init.body).source_table, 'source_table');
  assert.deepEqual(JSON.parse(calls[1].init.body).dialect, 'sqlite');
});

test('demo execution always sends synthetic=true to the demo route', async () => {
  const calls = installFetch();
  await api.demoExecutePlan({mapping, steps, rows: [{_id: '1', a: 'x'}]});
  assert.equal(calls[0].url, '/api/v1/demo/execute');
  assert.equal(JSON.parse(calls[0].init.body).synthetic, true);
});
