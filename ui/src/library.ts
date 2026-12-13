// Deterministic local text evidence. Neither retrieval nor term overlap is adjudication.
export type Passage = { locator: string; text: string };
export type DocumentRecord = { name: string; sha256: string; size: number; passages: Passage[]; emptyPages: number[] };
export type Hit = { name: string; sha256: string; locator: string; text: string; matched: string[]; total: number };
export const MAX_FILE = 25 * 1024 * 1024;
export const MAX_TEXT = 2_000_000;
export const MAX_PAGES = 500;
export function textPassages(text: string): Passage[] {
  if (text.length > MAX_TEXT) throw new Error("Text exceeds local indexing limit");
  const lines=text.split(/\r\n|\n|\r/);
  if(lines.length>20_000)throw new Error("Text exceeds 20,000-line limit");
  return lines.flatMap((text,i)=>text.trim()?[{locator:"Line "+(i+1),text}]:[]);
}
const stop = new Set("a an the of to and or in on for is are be by as at from with that this it shall must should may will not".split(" "));
export function terms(text: string): string[] {
  return [...new Set((text.toLowerCase().match(/[\p{L}\p{N}]+/gu)||[]).filter(t=>!stop.has(t)))];
}
type IndexedPassage = { doc: DocumentRecord; passage: Passage; tokens?: Set<string> };
function indexDocuments(docs: DocumentRecord[], tokenize: boolean): IndexedPassage[] {
  return docs.flatMap(doc=>doc.passages.map(passage=>({doc,passage,tokens:tokenize?new Set(terms(passage.text)):undefined})));
}
function searchIndex(index: IndexedPassage[], query: string, mode: "phrase"|"terms", limit:number): Hit[] {
  const q=query.trim().toLowerCase(), tokens=terms(q);
  if(!q || (mode==="terms"&&!tokens.length))return [];
  const hits: Hit[]=[];
  for(const {doc:d,passage:p,tokens:passageTerms} of index){
    const found=mode==="phrase"?(p.text.toLowerCase().includes(q)?[q]:[]):tokens.filter(t=>passageTerms!.has(t));
    if(found.length)hits.push({name:d.name,sha256:d.sha256,locator:p.locator,text:p.text,matched:found,total:mode==="phrase"?1:tokens.length});
  }
  return hits.sort((a,b)=>b.matched.length-a.matched.length || (a.sha256<b.sha256?-1:a.sha256>b.sha256?1:0) || (a.locator<b.locator?-1:a.locator>b.locator?1:0)).slice(0,limit);
}
export function searchDocuments(docs: DocumentRecord[], query: string, mode: "phrase"|"terms" = "phrase", limit=30): Hit[] {
  return searchIndex(indexDocuments(docs,mode==="terms"),query,mode,limit);
}
export function parseRequirements(text: string): {id:string;text:string}[] {
  if(text.length>100_000)throw new Error("Requirements exceed 100,000 characters");
  const rows=text.split(/\r\n|\n|\r/).flatMap((s,i)=>s.trim()?[{id:"Line "+(i+1),text:s.trim()}]:[]);
  if(rows.some(r=>r.text.length>2000))throw new Error("Each requirement must be 2,000 characters or fewer");
  if(rows.length>200)throw new Error("Use at most 200 requirements per comparison");
  if(!rows.length)throw new Error("Enter at least one requirement");
  return rows;
}
export function compareRequirements(docs: DocumentRecord[], text: string) {
  const requirements=parseRequirements(text);
  const index=indexDocuments(docs,true);
  return requirements.map(r=>({...r,candidates:searchIndex(index,r.text,"terms",5),status:"requires_review" as const}));
}
