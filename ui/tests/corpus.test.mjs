import test from 'node:test';
import assert from 'node:assert/strict';
import { parseCorpus } from '../src/corpus.ts';
const hash = 'a'.repeat(64);
const source = { id: 'EXAMPLE', editionId: 'EXAMPLE-1', sha256: hash, pages: 3, bytes: 500, url: 'https://example.org/source.pdf', file: 'source.pdf', lockStatus: 'locked' };
const record = { schemaVersion: '1.0', provisionKey: 'example-1', family: 'EXAMPLE', anchors: [{ editionId: source.editionId, sourceSha256: hash, pdfPage: 2, section: 'Example', cue: 'Retain the record.' }], classification: { authorityClassification: 'guidance', currency: { status: 'unverified' } }, assessment: { outcome: 'missing', rationale: 'Not found in sample baseline.', baselineRefs: [], missingDetail: ['Retention record'], evaluatedAgainst: { baselineId: 'sample', capsfCommit: 'b'.repeat(40) } }, proposedAmendment: null };
const parse = (records = [record], sources = [source]) => parseCorpus(JSON.stringify({sources}),records.map(r=>JSON.stringify(r)).join('\n'));
test('imports a pinned source and unverified candidate finding', () => { const [r] = parse(); assert.equal(r.outcome,'missing'); assert.equal(r.page,2); assert.equal(r.source.sha256,hash); });
test('rejects duplicate provisions and editions', () => { assert.throws(()=>parse([record,record]),/Duplicate provision/); assert.throws(()=>parse([record],[source,source]),/Duplicate edition/); });
test('rejects mismatched source hash, page, family or lock state', () => {
  for (const change of [{sourceSha256:'b'.repeat(64)},{pdfPage:4},{pdfPage:0}]) assert.throws(()=>parse([{...record,anchors:[{...record.anchors[0],...change}]}]),/Anchor|positive/);
  assert.throws(()=>parse([{...record,family:'OTHER'}]),/Anchor/);
  assert.throws(()=>parse([record],[{...source,lockStatus:'missing'}]),/Anchor/);
});
test('rejects unsupported schemas, outcomes and anchor counts', () => {
  assert.throws(()=>parse([{...record,schemaVersion:'2.0'}]),/schema/);
  assert.throws(()=>parse([{...record,assessment:{...record.assessment,outcome:'approved'}}]),/outcome/);
  assert.throws(()=>parse([{...record,anchors:[]}]),/one anchor/);
});
test('rejects empty export and malformed JSON', () => { assert.throws(()=>parse([]),/No provisions/); assert.throws(()=>parseCorpus(JSON.stringify({sources:[source]}),'not JSON'),/Provision line 1/); });
