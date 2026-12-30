/*
AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free)
AI-Provider: opencode
AI-Tool: OpenCode
AI-Role: Author
*/
import test from 'node:test';
import assert from 'node:assert/strict';
import {build} from 'esbuild';
const built=await build({entryPoints:['src/mappingStatus.ts'],bundle:true,format:'esm',platform:'node',write:false});
const {readStructuralCheck}=await import('data:text/javascript;base64,'+Buffer.from(built.outputFiles[0].text).toString('base64'));

test('reports structural completeness without claiming governance approval',()=>{
  const result=readStructuralCheck({digest:'abc',structural_complete:true,structural_problems:[],approved:true});
  assert.deepEqual(result,{kind:'complete',digest:'abc',problems:[]});
});

test('surfaces structural problems and ignores approval-like legacy fields',()=>{
  const result=readStructuralCheck({
    digest:'def',
    structural_complete:false,
    structural_problems:['missing level 4',''],
    approval_problems:['should not be used'],
  });
  assert.deepEqual(result,{kind:'incomplete',digest:'def',problems:['missing level 4']});
});

test('does not treat legacy approved=true as a structural or governance result',()=>{
  assert.equal(readStructuralCheck({approved:true,approval_problems:[]}),null);
  assert.equal(readStructuralCheck({structural_complete:'yes'}),null);
  assert.equal(readStructuralCheck(null),null);
});
