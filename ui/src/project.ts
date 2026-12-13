import {MAX_FILE,MAX_PAGES,MAX_TEXT,type DocumentRecord} from "./library";
export const MAX_PROJECT_BYTES=32*1024*1024;
export type Project={schemaVersion:1;kind:"sematik-local-project";name:string;documents:DocumentRecord[];requirements:string;query:string;active:"search"|"compare"};
type Obj=Record<string,unknown>;
function object(x:unknown):Obj{
  if(!x||typeof x!=="object"||Array.isArray(x))throw new Error("Expected object");
  return x as Obj;
}
function string(x:unknown,max:number,nonempty=false):string{
  if(typeof x!=="string"||x.length>max||(nonempty&&!x.trim()))throw new Error("Invalid or oversized project text");
  return x;
}
function integer(x:unknown,min:number,max:number):number{
  if(typeof x!=="number"||!Number.isSafeInteger(x)||x<min||x>max)throw new Error("Invalid project number");
  return x;
}
function array(x:unknown,max:number):unknown[]{
  if(!Array.isArray(x)||x.length>max)throw new Error("Invalid or oversized project collection");
  return x;
}
// A project carries extracted text and *claimed* original digests, not original bytes.
// Validate structure, not authenticity; ignore unknown fields and recompute reports.
export function parseProject(text:string):Project{
  if(new TextEncoder().encode(text).length>MAX_PROJECT_BYTES)throw new Error("Project exceeds file size limit");
  const p=object(JSON.parse(text));
  if(p.schemaVersion!==1||p.kind!=="sematik-local-project")throw new Error("Unsupported project format");
  const name=string(p.name,120,true),requirements=string(p.requirements,100000),query=string(p.query,2000);
  if(p.active!=="search"&&p.active!=="compare")throw new Error("Invalid workspace view");
  const hashes=new Set<string>();let total=0;
  const documents=array(p.documents,20).map(entry=>{
    const d=object(entry),name=string(d.name,1024,true),sha256=string(d.sha256,64,true);
    if(!/^[a-f0-9]{64}$/.test(sha256)||hashes.has(sha256))throw new Error("Invalid or duplicate source digest");
    hashes.add(sha256);
    const size=integer(d.size,1,MAX_FILE),isPdf=/\.pdf$/i.test(name);
    if(!isPdf&&!/\.(txt|md|csv|json|jsonl)$/i.test(name))throw new Error("Unsupported source type");
    const locators=new Set<string>();
    const passages=array(d.passages,isPdf?MAX_PAGES:20000).map(entry=>{
      const v=object(entry),locator=string(v.locator,32,true),text=string(v.text,MAX_TEXT,true);
      const match=(isPdf?/^PDF page ([1-9]\d*)$/:/^Line ([1-9]\d*)$/).exec(locator);
      if(!match||Number(match[1])>(isPdf?MAX_PAGES:20000)||locators.has(locator))throw new Error("Invalid or duplicate source locator");
      locators.add(locator);total+=text.length;
      if(total>MAX_TEXT)throw new Error("Project exceeds indexed text limit");
      return {locator,text};
    });
    if(!passages.length)throw new Error("Source has no extracted text");
    const emptyPages=array(d.emptyPages,isPdf?MAX_PAGES:0).map(n=>integer(n,1,MAX_PAGES));
    if(new Set(emptyPages).size!==emptyPages.length||emptyPages.some(n=>locators.has("PDF page "+n)))throw new Error("Invalid empty page references");
    return {name,sha256,size,passages,emptyPages};
  });
  return {schemaVersion:1,kind:"sematik-local-project",name,documents,requirements,query,active:p.active};
}
export function serializeProject(project:Project):string{
  const text=JSON.stringify(project);
  return JSON.stringify(parseProject(text),null,2);
}
