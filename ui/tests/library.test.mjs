import test from 'node:test';
import assert from 'node:assert/strict';
import {textPassages,searchDocuments,compareRequirements,parseRequirements} from '../src/library.ts';
const docs=[{name:'policy.txt',sha256:'a'.repeat(64),size:90,emptyPages:[],passages:textPassages('Records must be retained for seven years.\n\nRecords must not be destroyed.\nA separate policy.')}];
test('retains physical line numbers',()=>assert.equal(docs[0].passages[1].locator,'Line 3'));
test('phrase search preserves exact source context and digest',()=>{const [h]=searchDocuments(docs,'SEVEN YEARS');assert.equal(h.locator,'Line 1');assert.equal(h.sha256,docs[0].sha256);assert.match(h.text,/retained/);});
test('comparison is deterministic and never asserts coverage, even with all terms',()=>{const input='Records must be retained for seven years.\n\nUnicorn';const a=compareRequirements(docs,input);assert.deepEqual(a,compareRequirements(docs,input));assert.equal(a[0].candidates[0].locator,'Line 1');assert.equal(a[0].status,'requires_review');assert.equal(a[1].id,'Line 3');assert.deepEqual(a[1].candidates,[]);});
test('negated statements remain candidates rather than compliance conclusions',()=>{const [r]=compareRequirements(docs,'Records must be destroyed.');assert.equal(r.status,'requires_review');assert.match(r.candidates[0].text,/not be destroyed/);});
test('rejects empty and oversized inputs',()=>{assert.throws(()=>parseRequirements(' '),/at least one/);assert.throws(()=>parseRequirements('a'.repeat(2001)),/2,000/);assert.throws(()=>textPassages('\n'.repeat(20000)),/20,000/);});
