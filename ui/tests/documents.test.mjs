/*
AI-Model: Big Pickle (big-pickle)
AI-Provider: opencode
AI-Tool: OpenCode subagent
AI-Role: Author (exact version unavailable)
*/
import test from 'node:test';
import assert from 'node:assert/strict';
import {build} from 'esbuild';
const built=await build({entryPoints:['src/documents.ts'],bundle:true,format:'esm',platform:'node',write:false,define:{'import.meta.env.DEV':'false'}});
const {parseDocumentList,parsePassageHits,parseServerDocument,statusLabel}=await import('data:text/javascript;base64,'+Buffer.from(built.outputFiles[0].text).toString('base64'));

const doc={document_id:'a'.repeat(32),name:'policy.pdf',size:1234,sha256:'b'.repeat(64),status:'ready',version:1,revision:2,passage_count:3};
test('parses document list from array or wrapped response',()=>{
  assert.deepEqual(parseDocumentList([doc]),[doc]);
  assert.deepEqual(parseDocumentList({documents:[doc]}),[doc]);
  assert.equal(statusLabel('ready'),'Ready');
});
test('rejects invalid list and missing required document fields',()=>{
  assert.throws(()=>parseDocumentList({nope:[]}),/Invalid document list/);
  for(const patch of [{document_id:''},{name:5},{size:-1},{sha256:''},{version:'1'},{version:0},{revision:null},{revision:0},{passage_count:1.5}]) assert.throws(()=>parseDocumentList([{...doc,...patch}]));
});
test('preserves unknown status and failed extraction detail',()=>{
  assert.equal(parseServerDocument({...doc,status:'weird'}).status,'unknown');
  const failed=parseServerDocument({...doc,status:'failed',error:'extraction timeout'});
  assert.equal(failed.error,'extraction timeout');
});
test('accepts list records without passage_count and error_code aliases',()=>{
  const listed=parseServerDocument({...doc,passage_count:undefined,error_code:'extraction_unavailable'});
  assert.equal(listed.passage_count,0);
  assert.equal(listed.error,'extraction_unavailable');
  assert.equal(statusLabel('uploaded'),'Uploaded');
});
test('parses cited passage hits from supported response shapes',()=>{
  const hits=[{document_id:doc.document_id,document_name:'policy.pdf',locator:'PDF page 2',text:'Records shall be retained.'}];
  assert.deepEqual(parsePassageHits(hits),hits);
  assert.deepEqual(parsePassageHits({passages:hits}),hits);
  assert.deepEqual(parsePassageHits({results:hits}),hits);
});
test('fills document citation from wrapper and accepts search snippets',()=>{
  const scoped=[{ordinal:1,locator:'Line 1',text:'hello world'}];
  assert.equal(parsePassageHits({document_id:doc.document_id,passages:scoped})[0].document_id,doc.document_id);
  const searched=[{document_id:doc.document_id,name:'policy.pdf',locator:'PDF page 1',snippet:'bounded snippet'}];
  assert.equal(parsePassageHits({results:searched})[0].text,'bounded snippet');
});
test('rejects passage records without a locator or text citation',()=>{
  assert.throws(()=>parsePassageHits({passages:[{document_id:doc.document_id,text:'x'}]}),/locator/);
  assert.throws(()=>parsePassageHits({passages:[{document_id:doc.document_id,locator:'Line 1'}]}),/text/);
  assert.throws(()=>parsePassageHits({passages:'no'}),/Invalid passage response/);
});
