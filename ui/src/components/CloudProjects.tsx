import {useRef,useState} from "react";
import {createCloud,deleteCloud,listCloud,openCloud,updateCloud,type CloudMeta} from "../cloudProjects";
import type {Project} from "../project";
type Props={snapshot:()=>Project;restore:(p:Project)=>void;disabled:boolean;workspaceVersion:number;setParentBusy:(busy:boolean)=>void};
export default function CloudProjects({snapshot,restore,disabled,workspaceVersion,setParentBusy}:Props){
  const [key,setKey]=useState("");
  const [connected,setConnected]=useState(false);
  const [rows,setRows]=useState<CloudMeta[]>([]);
  const [current,setCurrent]=useState<{item:CloudMeta;version:number}|null>(null);
  const [offset,setOffset]=useState(0);
  const [message,setMessage]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const running=useRef(false);
  const locked=disabled||busy;
  const linked=current?.version===workspaceVersion?current.item:null;
  async function run(fn:()=>Promise<void>){
    if(running.current||disabled)return;
    running.current=true;setBusy(true);setParentBusy(true);setError("");setMessage("");
    try{await fn();}catch(e){setError(e instanceof Error?e.message:"Cloud request failed");}
    finally{running.current=false;setBusy(false);setParentBusy(false);}
  }
  async function refresh(page=0){const r=await listCloud(key,page);setRows(r);setOffset(page);setConnected(true);}
  function disconnect(){setKey("");setConnected(false);setRows([]);setCurrent(null);setMessage("");setError("");setOffset(0);}
  return <section className="work-card space-y-3">
    <div><h3 className="font-semibold">Cloud projects <span className="text-xs text-amber-300">Restricted preview</span></h3><p className="text-sm text-slate-400">Optional hosted storage. Use synthetic or approved test data only. Saving explicitly sends extracted text to the preview database. Local files remain available.</p></div>
    {!connected?<div className="flex flex-wrap gap-2 items-end"><label className="flex-1 text-sm min-w-[180px]">Preview access key<input type="password" autoComplete="off" spellCheck={false} aria-label="Preview access key" className="work-input mt-1" value={key} disabled={locked} onChange={e=>setKey(e.target.value.trim())}/></label><button className="work-primary" disabled={locked||!key} onClick={()=>void run(async()=>{await refresh();setMessage("Connected to preview storage.");})}>Connect storage</button></div>:<>
    <div className="flex flex-wrap gap-2"><button className="work-button" disabled={locked} onClick={()=>void run(()=>refresh())}>Refresh cloud projects</button><button className="work-button" disabled={locked} onClick={disconnect}>Disconnect</button><button className="work-primary" disabled={locked} onClick={()=>{if(!window.confirm("Send this project snapshot to hosted preview storage? Use approved test data only."))return;void run(async()=>{const item=await createCloud(key,snapshot());setCurrent({item,version:workspaceVersion});setMessage("Cloud project saved.");await refresh();});}}>Save cloud copy</button>{linked&&<button className="work-primary" disabled={locked} onClick={()=>{if(!window.confirm("Replace the saved cloud project with this snapshot?"))return;void run(async()=>{const item=await updateCloud(key,linked,snapshot());setCurrent({item,version:workspaceVersion});setMessage("Cloud project updated.");await refresh();});}}>Update cloud project (r{linked.revision})</button>}</div>
    <div className="space-y-2">{rows.map(item=><div key={item.project_id} className="flex flex-wrap justify-between gap-2 items-center border border-slate-700 rounded p-3"><div className="min-w-0"><p className="font-medium break-words">{item.name}</p><p className="text-xs text-slate-400">Revision {item.revision} · {item.updated_at}</p></div><div className="flex gap-2"><button className="work-button" disabled={locked} onClick={()=>{if(!window.confirm("Replace the current workspace with this cloud snapshot? Save any unsaved work first."))return;void run(async()=>{const record=await openCloud(key,item);restore(record.snapshot);setCurrent({item:record,version:workspaceVersion+1});setMessage("Cloud project opened.");});}}>Open cloud</button><button className="work-button text-red-300" disabled={locked} onClick={()=>{if(!window.confirm("Delete this saved cloud snapshot? This does not delete local files or backups."))return;void run(async()=>{await deleteCloud(key,item);if(current?.item.project_id===item.project_id)setCurrent(null);setMessage("Cloud project deleted.");await refresh();});}}>Delete cloud</button></div></div>)}{!rows.length&&<p className="text-sm text-slate-400">No projects on this page.</p>}</div>
    <div className="flex gap-2"><button className="work-button" disabled={locked||offset===0} onClick={()=>void run(()=>refresh(Math.max(0,offset-100)))}>Previous cloud page</button><button className="work-button" disabled={locked||rows.length!==100} onClick={()=>void run(()=>refresh(offset+100))}>Next cloud page</button></div>
    </>}
    {message&&<p role="status" className="text-sm text-teal-300">{message}</p>}{error&&<p role="alert" className="text-sm text-red-300">{error}</p>}
  </section>;
}
