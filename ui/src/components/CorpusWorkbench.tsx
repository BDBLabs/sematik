import { useEffect, useMemo, useRef, useState } from "react";
import { parseCorpus, fileDigest, type Finding } from "../corpus";
import { exportJson } from "../api";

const labels: Record<string,string> = { missing: "Candidate gap", partially_covered: "Partial coverage", fully_covered: "Claimed coverage", unknown: "Unresolved" };
export default function CorpusWorkbench() {
  const [lock, setLock] = useState<File | null>(null);
  const [records, setRecords] = useState<File | null>(null);
  const [rows, setRows] = useState<Finding[]>([]);
  const [pins, setPins] = useState<{ lock: string; records: string } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const [selected, setSelected] = useState("");
  const [notes, setNotes] = useState<Record<string,string>>({});
  const [verified, setVerified] = useState<Record<string,string>>({});
  const pdfUrls = useRef<Record<string,string>>({});
  useEffect(() => () => { Object.values(pdfUrls.current).forEach(URL.revokeObjectURL); }, []);
  const [pdfError, setPdfError] = useState("");
  const epoch = useRef(0);
  const visible = useMemo(() => rows.filter(r => (filter === "all" || r.outcome === filter) && [r.key,r.section,r.cue,r.rationale,...r.refs].join(" ").toLowerCase().includes(query.toLowerCase())), [rows,query,filter]);
  const current = visible.find(r => r.key === selected) || visible[0];
  function reset() {
    epoch.current++; Object.values(pdfUrls.current).forEach(URL.revokeObjectURL); pdfUrls.current = {}; setRows([]); setPins(null); setNotes({}); setVerified({}); setError(""); setPdfError(""); setBusy(false); setQuery(""); setFilter("all"); setSelected("");
  }
  async function load() {
    if (!lock || !records) return;
    reset(); const run = epoch.current; setBusy(true);
    try {
      if (lock.size > 10_000_000 || records.size > 50_000_000) throw new Error("Files exceed viewer limits");
      const [l,r,ld,rd] = await Promise.all([lock.text(),records.text(),fileDigest(lock),fileDigest(records)]);
      const parsed = parseCorpus(l,r);
      if (epoch.current !== run) return;
      setRows(parsed); setPins({lock:ld,records:rd});
    } catch (e) { if (epoch.current === run) setError(String(e)); }
    finally { if (epoch.current === run) setBusy(false); }
  }
  async function checkPdf(file: File, finding: Finding) {
    const run = epoch.current; setPdfError("");
    try {
      if (file.size !== finding.source.bytes) throw new Error("PDF size differs from source lock");
      const hash = await fileDigest(file);
      if (hash !== finding.source.sha256) throw new Error("PDF digest differs from source lock");
      if (epoch.current === run) {
        if (pdfUrls.current[hash]) URL.revokeObjectURL(pdfUrls.current[hash]);
        pdfUrls.current[hash] = URL.createObjectURL(file);
        setVerified(v => ({...v,[hash]:file.name}));
      }
    } catch(e) { if (epoch.current === run) setPdfError(String(e)); }
  }
  return <div className="space-y-5">
    <div className="flex flex-wrap justify-between items-end gap-3"><div><p className="text-xs uppercase tracking-widest text-teal-300">Knowledge workspace / Corpus</p><h1 className="text-3xl font-semibold mt-2">Review requirements coverage</h1><p className="text-slate-400 mt-1">Find source-backed discrepancies and prepare review notes.</p></div>
      <div className="flex flex-wrap gap-2"><button disabled={!visible.length} className="work-button" onClick={() => exportJson({status:"unverified_imported_findings",inputDigests:pins,findings:visible},"corpus-findings.json")}>Export filtered findings</button><button disabled={!Object.values(notes).some(v=>v.trim())} className="work-button" onClick={() => exportJson({status:"unapproved_review_draft",inputDigests:pins,notes:Object.entries(notes).filter(([,v])=>v.trim()).map(([key,note])=>({key,note,finding:rows.find(r=>r.key===key)}))},"corpus-review-draft.json")}>Export review draft</button></div></div>
    <section className="work-card"><h2 className="font-semibold">Open a corpus export</h2><p className="text-sm text-slate-400 mt-1">Choose the source lock and provision JSONL. Files stay in this browser; nothing is sent to an API. Export notes before opening different files or reloading.</p>
      <div className="grid md:grid-cols-2 gap-4 mt-4">
      <label className="text-sm">Source lock (sources.lock.json)<input className="work-input mt-2" type="file" accept=".json" onChange={e=>{reset();setLock(e.target.files?.[0]||null);}}/></label>
      <label className="text-sm">Provision records (AH401.jsonl)<input className="work-input mt-2" type="file" accept=".jsonl,.txt" onChange={e=>{reset();setRecords(e.target.files?.[0]||null);}}/></label></div>
      <button className="work-primary mt-4" disabled={!lock||!records||busy} onClick={load}>{busy?"Checking files…":"Open corpus"}</button>{error&&<p role="alert" className="text-red-300 mt-3">{error}</p>}
    </section>
    {rows.length>0&&<>
      <p className="rounded border border-amber-700/60 bg-amber-950/30 px-4 py-3 text-sm text-amber-200">All imported assessments are unverified claims, not approved requirements. Source-lock consistency is not independent source or legal verification.</p>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">{[["all","Provisions"],["missing","Candidate gaps"],["partially_covered","Partial coverage"],["fully_covered","Claimed coverage"]].map(([k,label])=><button key={k} onClick={()=>setFilter(k)} className={"work-card text-left "+(filter===k?"ring-2 ring-teal-400":"")}><span className="text-slate-400 text-sm">{label}</span><strong className="block text-3xl mt-1">{rows.filter(r=>k==="all"||r.outcome===k).length}</strong></button>)}</div>
      <div className="grid xl:grid-cols-[minmax(300px,2fr)_minmax(380px,3fr)] gap-4">
      <section className="work-card"><div className="flex gap-2 flex-wrap"><input aria-label="Search provisions" className="work-input flex-1" placeholder="Search provisions or requirement IDs" value={query} onChange={e=>setQuery(e.target.value)}/><select aria-label="Coverage filter" className="work-input !w-auto" value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">All findings</option>{Object.entries(labels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></div><p className="text-xs text-slate-400 my-3">{visible.length} results</p>
      <div className="max-h-[650px] overflow-y-auto space-y-2">{visible.map(r=><button key={r.key} onClick={()=>{setSelected(r.key);setPdfError("");}} className={"block w-full text-left border rounded-lg p-3 "+(current?.key===r.key?"border-teal-400 bg-teal-950/40":"border-slate-700 hover:bg-slate-800")}><span className="text-xs text-teal-300">{labels[r.outcome]} · {r.source.id} p. {r.page}</span><span className="block text-sm mt-1 font-medium">{r.section}</span><span className="block text-xs text-slate-400 mt-1 line-clamp-2">{r.cue}</span></button>)}{!visible.length&&<p className="text-slate-400">No matching provisions.</p>}</div></section>
      {current&&<section className="work-card space-y-4"><div><p className="text-xs text-teal-300">{current.key} · {labels[current.outcome]}</p><h2 className="text-xl font-semibold mt-1">{current.section}</h2></div><div className="border-l-2 border-teal-500 pl-4"><p className="text-xs text-slate-400 mb-1">Source excerpt · {current.source.editionId} · PDF page {current.page}</p><p>{current.cue}</p></div>
      <div className="text-xs text-slate-400 break-all">Authority claim: {current.authority}<br/>Currency: {current.currency}<br/>Baseline: {current.baseline}<br/>Revision: {current.revision}<br/>Source SHA-256: {current.source.sha256}</div>
      <div><label className="text-sm">Verify original PDF against source lock<input className="work-input mt-1" type="file" accept=".pdf" onChange={e=>{const f=e.target.files?.[0];if(f)void checkPdf(f,current);}}/></label>{verified[current.source.sha256]&&<p className="text-teal-300 text-sm mt-1">PDF bytes match lock. Quotation not independently checked. <a className="underline" href={pdfUrls.current[current.source.sha256]+"#page="+current.page} target="_blank" rel="noopener noreferrer">Open cited page ↗</a></p>}{pdfError&&<p role="alert" className="text-red-300 text-sm">{pdfError}</p>}</div>
      <div><h3 className="font-semibold">Assessment rationale</h3><p className="text-sm text-slate-300 mt-1">{current.rationale}</p></div>
      <div><h3 className="font-semibold">Requirement references</h3><p className="text-sm text-slate-300 mt-1">{current.refs.join(", ")||"None recorded"}</p></div>
      <div><h3 className="font-semibold">Missing detail</h3>{current.missing.length?<ul className="list-disc pl-5 text-sm text-slate-300">{current.missing.map((m,i)=><li key={i}>{m}</li>)}</ul>:<p className="text-sm text-slate-400">None recorded</p>}</div>
      {current.amendment&&<div><h3 className="font-semibold">Proposed amendment (draft)</h3><p className="text-sm text-slate-300">{current.amendment}</p></div>}
      <label className="block font-semibold">Your review notes<textarea className="work-input mt-2 min-h-24 font-normal" value={notes[current.key]||""} onChange={e=>setNotes(n=>({...n,[current.key]:e.target.value}))} placeholder="What needs clarification or independent verification?"/></label>
      </section>}</div>
    </>}
  </div>;
}
