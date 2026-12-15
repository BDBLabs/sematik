import {useMemo,useRef,useState} from "react";
import {importDocument} from "../documentImport";
import {searchDocuments,compareRequirements,MAX_TEXT,type DocumentRecord} from "../library";
import {parseProject,serializeProject,MAX_PROJECT_BYTES} from "../project";
import CloudProjects from "./CloudProjects";
import type {Project} from "../project";
import {exportJson} from "../api";

export default function KnowledgeLibrary(){
  const [projectName,setProjectName]=useState("Untitled project");
  const [projectNotice,setProjectNotice]=useState("");
  const [projectError,setProjectError]=useState("");
  const [restored,setRestored]=useState(false);
  const [docs,setDocs]=useState<DocumentRecord[]>([]);
  const [busy,setBusy]=useState(false);
  const [cloudBusy,setCloudBusy]=useState(false);
  const [workspaceVersion,setWorkspaceVersion]=useState(0);
  const [message,setMessage]=useState("");
  const [query,setQuery]=useState("");
  const [selected,setSelected]=useState("");
  const [requirements,setRequirements]=useState("");
  const [comparison,setComparison]=useState<ReturnType<typeof compareRequirements>|null>(null);
  const [compareError,setCompareError]=useState("");
  const [page,setPage]=useState(0);
  const [active,setActive]=useState<"search"|"compare">("search");
  const inFlight=useRef(false);
  const hits=useMemo(()=>searchDocuments(docs,query),[docs,query]);
  const doc=docs.find(d=>d.sha256===selected)||docs[0];
  function snapshot():Project{return {schemaVersion:1,kind:"sematik-local-project",name:projectName,documents:docs,requirements,query,active};}
  function restore(p:Project){
    setProjectName(p.name);setDocs(p.documents);setRequirements(p.requirements);setQuery(p.query);setActive(p.active);setSelected("");setPage(0);setComparison(null);setCompareError("");setMessage("");setRestored(true);setWorkspaceVersion(v=>v+1);
  }
  function saveProject(){
    setProjectError("");setProjectNotice("");
    try{
      const json=serializeProject(snapshot());
      const blob=new Blob([json],{type:"application/json"});
      if(blob.size>MAX_PROJECT_BYTES)throw new Error("Project exceeds file size limit");
      const url=URL.createObjectURL(blob),a=document.createElement("a");
      a.href=url;a.download="sematik-project.json";a.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
      setProjectNotice("Project download requested. Keep the file in an authorized location.");
    }catch(e){setProjectError(String(e));}
  }
  async function openProject(file:File){
    if(inFlight.current)return;
    if((docs.length||requirements.trim()||projectName!=="Untitled project")&&!window.confirm("Replace the current document library? Save a project file first if you need to keep it."))return;
    inFlight.current=true;setBusy(true);setProjectError("");setProjectNotice("");
    try{
      if(file.size>MAX_PROJECT_BYTES)throw new Error("Project exceeds file size limit");
      const p=parseProject(await file.text());
      restore(p);
      setProjectNotice("Project opened. Run the requirements comparison again to regenerate candidates.");
    }catch(e){setProjectError(String(e));}
    finally{setBusy(false);inFlight.current=false;}
  }
  function newProject(){
    if(inFlight.current)return;
    if((docs.length||requirements.trim()||projectName!=="Untitled project")&&!window.confirm("Clear the current document library? Save a project file first if you need to keep it."))return;
    setWorkspaceVersion(v=>v+1);setProjectName("Untitled project");setDocs([]);setRequirements("");setQuery("");setSelected("");setPage(0);setActive("search");setComparison(null);setCompareError("");setMessage("");setProjectError("");setProjectNotice("");setRestored(false);
  }
  async function add(files:File[]){
    if(inFlight.current)return;
    inFlight.current=true;setBusy(true);setMessage("");
    const next=[...docs], errors:string[]=[];
    for(const file of files){
      try{
        if(next.length>=20)throw new Error("Library limit: 20 documents");
        const d=await importDocument(file);
        if(next.some(x=>x.sha256===d.sha256))throw new Error("Identical file already in library");
        if(next.reduce((n,x)=>n+x.passages.reduce((sum,p)=>sum+p.text.length,0),0)+d.passages.reduce((n,p)=>n+p.text.length,0)>MAX_TEXT)throw new Error("Library text limit reached (2 million characters)");
        next.push(d);
      }catch(e){errors.push(file.name+": "+(e instanceof Error?e.message:String(e)));}
    }
    setDocs(next);setComparison(null);setMessage(errors.join("\n"));setBusy(false);inFlight.current=false;
  }
  function remove(hash:string){setPage(0);setDocs(d=>d.filter(x=>x.sha256!==hash));setComparison(null);setMessage("");}
  function run(){
    setCompareError("");setComparison(null);
    try{if(!docs.length)throw new Error("Add documents first");setComparison(compareRequirements(docs,requirements));}
    catch(e){setCompareError(String(e));}
  }
  return <div className="space-y-5">
    <header><p className="text-xs uppercase tracking-widest text-teal-300">Knowledge workspace · Local document tools</p><h2 className="text-3xl font-semibold mt-2">Document library</h2><p className="text-slate-400 mt-1">Open institutional records, find evidence, and check requirements against your own documents. This is a local-only workspace; nothing is uploaded automatically.</p><p className="text-sm text-teal-300 mt-2"><a className="underline" href="?tab=library&view=server">Switch to the server-backed Knowledge Library</a> to upload, search and manage documents in your configured session.</p></header>
    <section className="work-card space-y-3">
      <div className="flex flex-wrap gap-3 items-end justify-between"><label className="block text-sm flex-1 min-w-[200px]">Project name<input aria-label="Project name" maxLength={120} disabled={busy||cloudBusy} className="work-input mt-1" value={projectName} onChange={e=>setProjectName(e.target.value)}/></label>
        <div className="flex flex-wrap gap-2"><button className="work-primary" disabled={busy||cloudBusy||!projectName.trim()} onClick={saveProject}>Save project</button><label className="work-button cursor-pointer">Open project<input aria-label="Open project" disabled={busy||cloudBusy} type="file" accept=".json" className="block text-xs max-w-44 mt-1" onChange={e=>{const f=e.target.files?.[0];e.target.value="";if(f)void openProject(f);}}/></label><button className="work-button" disabled={busy||cloudBusy} onClick={newProject}>New project</button></div></div>
      <p className="text-sm text-slate-400">Save an explicit project file with extracted text, source metadata, search and requirements. Original PDFs and Corpus review drafts are not included. The file is unencrypted; protect it as you would the original documents.</p>
      {restored&&<p className="text-sm text-amber-200">Restored snapshot: source digests and extracted passages are imported claims. Original bytes have not been reverified.</p>}
      {projectNotice&&<p role="status" className="text-teal-300 text-sm">{projectNotice}</p>}{projectError&&<p role="alert" className="text-red-300 text-sm">{projectError}</p>}
    </section>
    <CloudProjects snapshot={snapshot} restore={restore} disabled={busy} workspaceVersion={workspaceVersion} setParentBusy={setCloudBusy}/>
    <section className="work-card"><div className="flex flex-wrap items-center justify-between gap-4"><div><h3 className="font-semibold">Add source documents</h3><p className="text-sm text-slate-400">PDF with text layer, TXT, Markdown, CSV or JSON. Up to 20 documents, 25 MB each, 2 million indexed characters total; text files up to 20,000 lines.</p></div><label className="work-primary cursor-pointer">{busy?"Reading files…":"Choose files"}<input aria-label="Add source documents" type="file" multiple accept=".pdf,.txt,.md,.csv,.json,.jsonl" disabled={busy||cloudBusy} className="block text-xs mt-1 max-w-56" onChange={e=>{const files=Array.from(e.target.files||[]);e.target.value="";void add(files);}}/></label></div>
    <p className="text-sm text-amber-200 mt-3">Nothing is uploaded or saved automatically. Use Save project before leaving. Text extraction may omit scanned content, tables or formatting. Verify against the original.</p>{message&&<p role="alert" className="text-red-300 whitespace-pre-wrap text-sm mt-3">{message}</p>}</section>
    <div className="grid lg:grid-cols-[minmax(230px,1fr)_minmax(0,3fr)] gap-4">
      <aside className="work-card space-y-3"><h3 className="font-semibold">{docs.length} source documents</h3>{!docs.length&&<p className="text-sm text-slate-400">Choose files to begin.</p>}{docs.map(d=><div key={d.sha256} className={"rounded border p-3 "+(doc?.sha256===d.sha256?"border-teal-400":"border-slate-700")}><button className="text-left break-all font-medium text-sm w-full" disabled={cloudBusy} onClick={()=>{setSelected(d.sha256);setPage(0);setQuery("");setActive("search");}}>{d.name}</button><p className="text-xs text-slate-400">{d.passages.length} text locations · {d.size.toLocaleString()} bytes</p>{d.emptyPages.length>0&&<p className="text-xs text-amber-300">{d.emptyPages.length} pages without extracted text</p>}<button className="text-xs text-red-300 mt-2" disabled={busy||cloudBusy} onClick={()=>remove(d.sha256)}>Remove</button></div>)}</aside>
      <section className="work-card space-y-4 min-w-0"><div className="flex gap-2"><button className={active==="search"?"work-primary":"work-button"} disabled={cloudBusy} onClick={()=>setActive("search")}>Search & read</button><button className={active==="compare"?"work-primary":"work-button"} disabled={cloudBusy} onClick={()=>setActive("compare")}>Compare requirements</button></div>
      {active==="search"?<><label className="block text-sm">Find exact phrase across documents<input className="work-input mt-1" placeholder="Search for a phrase" maxLength={2000} disabled={cloudBusy} value={query} onChange={e=>setQuery(e.target.value)}/></label>
        {query.trim()?<><p className="text-sm text-slate-400">{hits.length} displayed matches (up to 30). No match is not proof of absence.</p>{hits.map((h,i)=><article key={h.sha256+h.locator+i} className="border border-slate-700 rounded p-3"><p className="text-xs text-teal-300 break-all">{h.name} · {h.locator}</p><p className="text-sm whitespace-pre-wrap break-words mt-2">{h.text}</p></article>)}</>:doc?<><h3 className="font-semibold break-all">{doc.name}</h3><p className="text-xs text-slate-400 break-all">SHA-256: {doc.sha256}</p><div className="flex items-center gap-3 text-sm"><button className="work-button" disabled={page===0} onClick={()=>setPage(p=>p-1)}>Previous</button><span>{page*25+1}–{Math.min((page+1)*25,doc.passages.length)} of {doc.passages.length}</span><button className="work-button" disabled={(page+1)*25>=doc.passages.length} onClick={()=>setPage(p=>p+1)}>Next</button></div><div className="max-h-[650px] overflow-y-auto space-y-3">{doc.passages.slice(page*25,(page+1)*25).map(p=><article key={p.locator} className="border-b border-slate-700 pb-3"><p className="text-xs text-teal-300">{p.locator}</p><p className="text-sm whitespace-pre-wrap break-words">{p.text}</p></article>)}</div></>:null}</>:<>
        <label className="block text-sm">Requirements to check (one per line)<textarea className="work-input mt-2 min-h-32" value={requirements} disabled={busy||cloudBusy} onChange={e=>{setRequirements(e.target.value);setComparison(null);setCompareError("");}} placeholder="Records must be retained for seven years." maxLength={100000}/></label>
        <p className="text-xs text-slate-400">Ranks up to five passages per requirement by shared terms. This is candidate discovery, not semantic equivalence, compliance or a gap determination.</p>
        <div className="flex gap-2 flex-wrap"><button className="work-primary" disabled={busy||cloudBusy||!docs.length||!requirements.trim()} onClick={run}>Find supporting candidates</button><button className="work-button" disabled={!comparison} onClick={()=>exportJson({schemaVersion:1,method:"lexical-term-overlap-v1",status:"unadjudicated",sourceProvenance:restored?"restored_snapshot_unverified":"local_extraction",sources:docs.map(({name,sha256,size,emptyPages})=>({name,sha256,size,emptyPages})),requirements:comparison},"sematik-requirement-candidates.json")}>Export candidate report</button></div>
        {compareError&&<p role="alert" className="text-red-300">{compareError}</p>}
        {comparison&&<><p className="text-sm text-slate-300">{comparison.length} requirements examined · {comparison.filter(r=>!r.candidates.length).length} without lexical candidates</p>{comparison.map(r=><article key={r.id} className="border border-slate-700 rounded-lg p-4 space-y-3"><p className="text-xs text-amber-200">Requires review · {r.id}</p><h3 className="font-semibold">{r.text}</h3>{!r.candidates.length&&<p className="text-sm text-slate-400">No lexical candidates found. Investigate synonyms and extraction limitations.</p>}{r.candidates.map((h,i)=><div key={h.sha256+h.locator+i} className="border-l-2 border-teal-600 pl-3"><p className="text-xs text-teal-300 break-all">{h.name} · {h.locator} · {h.matched.length}/{h.total} terms</p><p className="text-xs text-slate-400">Shared terms: {h.matched.join(", ")}</p><details className="text-sm mt-1"><summary className="cursor-pointer">Read candidate passage</summary><p className="whitespace-pre-wrap break-words mt-2">{h.text}</p></details></div>)}</article>)}</>}
      </>}</section>
    </div>
  </div>;
}
