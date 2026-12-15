/*
AI-Model: Big Pickle (big-pickle)
AI-Provider: opencode
AI-Tool: OpenCode subagent
AI-Role: Author (exact version unavailable)
*/
import test from 'node:test';
import assert from 'node:assert/strict';
import {build} from 'esbuild';
const built=await build({entryPoints:['src/auth.ts'],bundle:true,format:'esm',platform:'node',write:false,define:{'import.meta.env.DEV':'false'}});
const {parseAuthSession,fetchAuthSession,authLoginUrl,logout}=await import('data:text/javascript;base64,'+Buffer.from(built.outputFiles[0].text).toString('base64'));

const session={authenticated:true,actor_id:'actor-1',tenant_id:'tenant-1',roles:['analyst']};
test('parses authenticated session with optional expiry',()=>{
  assert.deepEqual(parseAuthSession(session),session);
  assert.equal(parseAuthSession({...session,expires_at:'2026-01-01T00:00:00Z'}).expires_at,'2026-01-01T00:00:00Z');
});
test('rejects unauthenticated, malformed or fabricated sessions',()=>{
  assert.throws(()=>parseAuthSession({authenticated:false}),/not authenticated/);
  assert.throws(()=>parseAuthSession({...session,actor_id:''}),/actor/);
  assert.throws(()=>parseAuthSession({...session,tenant_id:5}),/tenant/);
  assert.throws(()=>parseAuthSession({...session,roles:['ok',3]}),/roles/);
  assert.throws(()=>parseAuthSession(null),/Invalid session/);
});
test('maps 401 to anonymous and uses same-origin error redirects',async()=>{
  const calls=[];
  const fetcher=async (url,init)=>{calls.push([url,init]);return {status:401,ok:false};};
  assert.equal(await fetchAuthSession(fetcher),null);
  assert.equal(calls[0][0],'/api/v1/auth/session');
  assert.equal(calls[0][1].credentials,'same-origin');
  assert.equal(calls[0][1].redirect,'error');
  assert.equal(authLoginUrl(),'/api/v1/auth/login');
});
test('surfaces unknown auth failures without inventing a session',async()=>{
  const fetcher=async ()=>({status:503,ok:false,text:async()=>'Identity provider unavailable'});
  await assert.rejects(()=>fetchAuthSession(fetcher),/Identity provider unavailable/);
});
test('sign-out sends the CSRF token from the non-HttpOnly cookie',async()=>{
  globalThis.document={cookie:'sematik_csrf=test-csrf-value; other=1'};
  const calls=[];
  const fetcher=async (url,init)=>{calls.push([url,init]);return {status:204,ok:true};};
  await logout(fetcher);
  assert.equal(calls[0][0],'/api/v1/auth/logout');
  assert.equal(calls[0][1].method,'POST');
  assert.equal(calls[0][1].credentials,'same-origin');
  assert.equal(calls[0][1].headers['X-CSRF-Token'],'test-csrf-value');
  assert.equal(calls[0][1].headers['Accept'],'application/json');
  delete globalThis.document;
});
