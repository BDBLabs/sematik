import test from 'node:test';
import assert from 'node:assert/strict';
import {build} from 'esbuild';
const built=await build({entryPoints:['src/project.ts'],bundle:true,format:'esm',platform:'node',write:false});
const {parseProject,serializeProject}=await import('data:text/javascript;base64,'+Buffer.from(built.outputFiles[0].text).toString('base64'));
const source={name:'policy.pdf',sha256:'a'.repeat(64),size:1200,passages:[{locator:'PDF page 1',text:'Records shall be retained.'}],emptyPages:[2]};
const project={schemaVersion:1,kind:'sematik-local-project',name:'Policy review',documents:[source],requirements:'Records shall be retained.',query:'retained',active:'compare'};
const parse=p=>parseProject(JSON.stringify(p));
test('snapshot round trip preserves documents, requirements and view',()=>assert.deepEqual(parseProject(serializeProject(project)),project));
test('rejects invalid versions, view, empty name, oversized collections',()=>{
  for(const patch of [{schemaVersion:2},{active:'other'},{name:' '},{documents:Array(21).fill(source)}])assert.throws(()=>parse({...project,...patch}));
});
test('rejects invalid or duplicate digest and locator',()=>{
  for(const docs of [[source,source],[{...source,sha256:'bad'}],[{...source,passages:[...source.passages,...source.passages]}],[{...source,passages:[{locator:'PDF page 501',text:'x'}]}],[{...source,emptyPages:[1]}]])assert.throws(()=>parse({...project,documents:docs}));
});
test('rejects aggregate text overflow and invalid document sizes',()=>{
  const long={...source,passages:[{locator:'PDF page 1',text:'x'.repeat(1_100_000)}]};
  assert.throws(()=>parse({...project,documents:[long,{...long,sha256:'b'.repeat(64)}]}),/indexed text/);
  assert.throws(()=>parse({...project,documents:[{...source,size:0}]}));
});
test('ignores injected findings, approval, and unrelated fields',()=>{
  const r=parse({...project,approved:true,comparison:[{status:'approved'}],documents:[{...source,authority:'controlling'}]});
  assert.deepEqual(r,project);
});
