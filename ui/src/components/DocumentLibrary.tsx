/*
AI-Model: Big Pickle (big-pickle)
AI-Provider: opencode
AI-Tool: OpenCode subagent
AI-Role: Author (exact version unavailable)
*/
import {useEffect, useState} from "react";
import {downloadDocumentUrl, listDocuments, retryDocument, deleteDocument, searchDocumentPassages, searchAllPassages, statusLabel, uploadDocument, type PassageHit, type ServerDocument} from "../documents";
import {type AuthState} from "../auth";
import SignIn from "./SignIn";

type Props = { auth: AuthState; onRefreshAuth: () => void };

export default function DocumentLibrary({auth, onRefreshAuth}: Props) {
  const [docs, setDocs] = useState<ServerDocument[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [query, setQuery] = useState("");
  const [searchScope, setSearchScope] = useState<"all" | string>("all");
  const [hits, setHits] = useState<PassageHit[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [busyDoc, setBusyDoc] = useState("");

  async function load() {
    setLoading(true); setError("");
    try { setDocs(await listDocuments()); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); setDocs([]); }
    finally { setLoading(false); }
  }

  useEffect(() => {
    if (auth.status === "authenticated") void load();
    else { setDocs([]); setError(""); }
  }, [auth.status]);

  async function upload(file: File | undefined) {
    if (!file) return;
    setError(""); setStatus(""); setUploadPct(0); setBusyDoc(file.name);
    try {
      const doc = await uploadDocument(file, setUploadPct);
      setStatus(`Uploaded ${doc.name}. Status: ${statusLabel(doc.status)}.`);
      await load();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setUploadPct(null); setBusyDoc(""); }
  }

  async function search(e: React.FormEvent) {
    e.preventDefault();
    if (!query.trim()) { setError("Enter a search phrase."); return; }
    setError(""); setStatus(""); setSearching(true); setHits(null);
    try {
      setHits(searchScope === "all" ? await searchAllPassages(query.trim()) : await searchDocumentPassages(searchScope, query.trim()));
    } catch (err) { setError(err instanceof Error ? err.message : String(err)); }
    finally { setSearching(false); }
  }

  async function retry(doc: ServerDocument) {
    setBusyDoc(doc.document_id); setError(""); setStatus("");
    try { const updated = await retryDocument(doc.document_id, doc.revision); setStatus(`Retry requested for ${updated.name}. Status: ${statusLabel(updated.status)}.`); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusyDoc(""); }
  }

  async function remove(doc: ServerDocument) {
    if (!window.confirm(`Delete "${doc.name}" from the server-backed library? This cannot be undone.`)) return;
    setBusyDoc(doc.document_id); setError(""); setStatus("");
    try { await deleteDocument(doc.document_id, doc.revision); setStatus(`Deleted ${doc.name}.`); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusyDoc(""); }
  }

  if (auth.status !== "authenticated") {
    return <div className="space-y-5">
      <header><p className="text-xs uppercase tracking-widest text-teal-300">Knowledge Library</p><h2 className="text-3xl font-semibold mt-2">Server-backed document library</h2></header>
      <SignIn auth={auth} onRefresh={onRefreshAuth} />
      <p className="text-sm text-slate-400">Sign in to upload, search, download and manage documents. Local document tools remain available under Advanced conversion → Local document tools.</p>
    </div>;
  }

  return <div className="space-y-5">
    <header className="flex flex-wrap justify-between gap-3 items-end">
      <div><p className="text-xs uppercase tracking-widest text-teal-300">Knowledge Library</p><h2 className="text-3xl font-semibold mt-2">Server-backed document library</h2><p className="text-slate-400 mt-1">Documents are stored and extracted by the configured service. Search results show cited locators but are not authoritative findings.</p></div>
      <button className="work-button" onClick={() => void load()} disabled={loading}>{loading ? "Loading…" : "Refresh"}</button>
    </header>

    <SignIn auth={auth} onRefresh={onRefreshAuth} />

    <section className="work-card space-y-2">
      <h3 className="font-semibold">Upload document</h3>
      <label className="work-primary inline-block cursor-pointer" aria-label="Upload document to server-backed library">
        {busyDoc && uploadPct !== null ? `Uploading… ${uploadPct}%` : "Choose file"}
        <input type="file" className="block text-xs mt-1 max-w-56" disabled={uploadPct !== null} onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; void upload(f); }} />
      </label>
      {uploadPct !== null && <div className="h-2 rounded bg-slate-700 w-full max-w-md"><div className="h-2 rounded bg-teal-400 transition-all" style={{width: `${uploadPct}%`}} /></div>}
      <p className="text-sm text-slate-400">Upload uses your current session. Unknown storage or identity configuration errors are shown as returned by the service.</p>
    </section>

    <p role="status" aria-live="polite" className="text-sm text-teal-300">{status}</p>
    {error && <p role="alert" className="text-sm text-red-300 whitespace-pre-wrap">{error}</p>}

    <section className="work-card space-y-3">
      <h3 className="font-semibold">Documents</h3>
      {loading && <p role="status" className="text-sm text-slate-400">Loading documents…</p>}
      {!loading && !docs.length && !error && <p className="text-sm text-slate-400">No documents have been uploaded yet.</p>}
      <div className="grid lg:grid-cols-2 gap-3">
        {docs.map((d) => <article key={d.document_id} className="border border-slate-700 rounded p-3 space-y-2 min-w-0">
          <div className="flex flex-wrap justify-between gap-2"><h4 className="font-medium break-all">{d.name}</h4><span className="text-xs rounded px-2 py-1 bg-slate-700">{statusLabel(d.status)}</span></div>
          <p className="text-xs text-slate-400 break-all">ID: {d.document_id}</p>
          <p className="text-xs text-slate-400 break-all">SHA-256: {d.sha256}</p>
          <p className="text-xs text-slate-400">{d.size.toLocaleString()} bytes · {d.passage_count} passage(s) · version {d.version} · revision {d.revision}</p>
          {d.error && <p role="alert" className="text-xs text-red-300 whitespace-pre-wrap">{d.error}</p>}
          <div className="flex flex-wrap gap-2">
            <button className="work-button" disabled={!!busyDoc} onClick={() => { setSearchScope(d.document_id); setStatus(`Searching within ${d.name}.`); }}>Search within</button>
            <a className="work-button inline-block" href={downloadDocumentUrl(d.document_id)}>Download</a>
            {d.status === "failed" && <button className="work-button" disabled={!!busyDoc} onClick={() => void retry(d)}>{busyDoc === d.document_id ? "Retrying…" : "Retry extraction"}</button>}
            <button className="work-button text-red-300" disabled={!!busyDoc} onClick={() => void remove(d)}>Delete</button>
          </div>
        </article>)}
      </div>
    </section>

    <section className="work-card space-y-3">
      <h3 className="font-semibold">Search passages</h3>
      <form className="flex flex-wrap gap-2 items-end" onSubmit={(e) => void search(e)}>
        <label className="text-sm min-w-[220px] flex-1">Phrase or terms
          <input className="work-input mt-1" value={query} maxLength={2000} onChange={(e) => setQuery(e.target.value)} aria-label="Passage search phrase" placeholder="Enter a phrase" />
        </label>
        <label className="text-sm">Scope
          <select className="work-input mt-1" value={searchScope} onChange={(e) => setSearchScope(e.target.value)} aria-label="Passage search scope">
            <option value="all">All documents</option>
            {docs.map((d) => <option key={d.document_id} value={d.document_id}>{d.name}</option>)}
          </select>
        </label>
        <button className="work-primary" type="submit" disabled={searching}>{searching ? "Searching…" : "Search"}</button>
      </form>
      {hits && <>
        <p className="text-sm text-slate-400">{hits.length} passage(s) returned. No match is not proof of absence.</p>
        {!hits.length && <p className="text-sm text-slate-400">No passages matched this query.</p>}
        {hits.map((h, i) => <article key={`${h.document_id}-${h.locator}-${i}`} className="border border-slate-700 rounded p-3">
          <p className="text-xs text-teal-300 break-all">{(h.document_name || docs.find((d) => d.document_id === h.document_id)?.name || h.document_id)} · {h.locator}</p>
          <p className="text-sm whitespace-pre-wrap break-words mt-2">{h.text}</p>
        </article>)}
      </>}
    </section>
  </div>;
}
