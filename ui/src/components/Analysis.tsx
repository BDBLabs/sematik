/*
AI-Model: Big Pickle (big-pickle)
AI-Provider: opencode
AI-Tool: OpenCode subagent
AI-Role: Author (exact version unavailable)
*/
import {useMemo, useState} from "react";
import {compareRequirements, searchDocuments, type Hit} from "../library";
import {exportJson} from "../api";
import {type AuthState} from "../auth";
import {listDocuments, searchAllPassages, type PassageHit, type ServerDocument} from "../documents";

type RequirementResult = { id: string; text: string; candidates: Hit[]; status: "requires_review" };
type LocalCandidate = { id: string; text: string; candidates: Hit[]; status: "requires_review" };

export default function Analysis({auth}: {auth: AuthState}) {
  const [question, setQuestion] = useState("");
  const [requirements, setRequirements] = useState("");
  const [mode, setMode] = useState<"local" | "server">("local");
  const [localText, setLocalText] = useState("");
  const [serverDocs, setServerDocs] = useState<ServerDocument[]>([]);
  const [results, setResults] = useState<LocalCandidate[] | null>(null);
  const [serverHits, setServerHits] = useState<PassageHit[] | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  const evidence = useMemo(() => {
    if (mode !== "local" || !localText.trim()) return [];
    try { return searchDocuments([{ name: "Pasted local text", sha256: "local-input", size: localText.length, passages: localText.split(/\r\n|\n|\r/).flatMap((t, i) => t.trim() ? [{ locator: `Line ${i + 1}`, text: t.trim() }] : []), emptyPages: [] }], question || requirements).slice(0, 10); }
    catch { return []; }
  }, [mode, localText, question, requirements]);

  async function loadServerDocs() {
    setError(""); setStatus(""); setBusy(true);
    try { const docs = await listDocuments(); setServerDocs(docs); setStatus(docs.length ? `${docs.length} document(s) loaded.` : "No server documents available."); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  function runLocal() {
    setError(""); setStatus(""); setResults(null); setServerHits(null);
    try {
      if (!localText.trim()) throw new Error("Paste local document text first.");
      if (!question.trim() && !requirements.trim()) throw new Error("Record a question or at least one requirement.");
      const docs = [{ name: "Pasted local text", sha256: "local-input", size: localText.length, passages: localText.split(/\r\n|\n|\r/).flatMap((t, i) => t.trim() ? [{ locator: `Line ${i + 1}`, text: t.trim() }] : []), emptyPages: [] }];
      const reqs = requirements.trim() ? requirements : question;
      const comparison: RequirementResult[] = compareRequirements(docs, reqs);
      setResults(comparison.map((r) => ({ id: r.id, text: r.text, candidates: r.candidates, status: r.status })));
      setStatus(`${comparison.length} requirement(s) examined using local lexical term overlap.`);
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  }

  async function runServer() {
    setError(""); setStatus(""); setServerHits(null); setResults(null);
    try {
      const q = (question || requirements).trim();
      if (!q) throw new Error("Record a question or requirement to search with.");
      setBusy(true);
      setServerHits(await searchAllPassages(q));
      setStatus("Passages retrieved from the server-backed library. Review provenance before relying on them.");
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  function exportReport() {
    exportJson({ schemaVersion: 1, method: mode === "local" ? "lexical-term-overlap-v1" : "server-passage-search", question, requirements, status: "unreviewed_non_authoritative", results: mode === "local" ? results : serverHits, sources: mode === "local" ? [{ name: "pasted_local_text", sha256: "local-input" }] : serverDocs.map(({ document_id, name, sha256, status: s }) => ({ document_id, name, sha256, status: s })) }, "sematik-analysis-candidates.json");
  }

  return <div className="space-y-5">
    <header><p className="text-xs uppercase tracking-widest text-teal-300">Analysis</p><h2 className="text-3xl font-semibold mt-2">Question-led candidate evidence</h2><p className="text-slate-400 mt-1">Record an institutional question locally, then gather cited candidate passages. Candidates are unreviewed and non-authoritative.</p></header>

    <section className="work-card space-y-3">
      <h3 className="font-semibold">Institutional question</h3>
      <label className="block text-sm">Question (stays in this browser until exported)
        <textarea className="work-input mt-1 min-h-24" maxLength={2000} value={question} onChange={(e) => { setQuestion(e.target.value); setResults(null); setServerHits(null); }} placeholder="What must be demonstrated for this control?" aria-label="Institutional question" />
      </label>
      <label className="block text-sm">Requirements (one per line)
        <textarea className="work-input mt-1 min-h-28" maxLength={100000} value={requirements} onChange={(e) => { setRequirements(e.target.value); setResults(null); setServerHits(null); }} placeholder="Records are retained for seven years." aria-label="Requirements" />
      </label>
      <p className="text-xs text-amber-200">Recording a question does not start a governed investigation or approval. Nothing here is authoritative.</p>
    </section>

    <section className="work-card space-y-3">
      <div className="flex flex-wrap gap-2"><button className={mode === "local" ? "work-primary" : "work-button"} onClick={() => { setMode("local"); setResults(null); setServerHits(null); }}>Local text analysis</button><button className={mode === "server" ? "work-primary" : "work-button"} onClick={() => { setMode("server"); setResults(null); setServerHits(null); }}>Server document search</button></div>
      {mode === "local" ? <>
        <label className="block text-sm">Local document text
          <textarea className="work-input mt-1 min-h-40" value={localText} onChange={(e) => setLocalText(e.target.value)} aria-label="Local document text" placeholder="Paste text from an authorized local source." />
        </label>
        {question.trim() && evidence.length > 0 && <div><p className="text-sm text-slate-400">{evidence.length} local lexical candidate passage(s) for the recorded question:</p>{evidence.map((h, i) => <article key={`${h.sha256}-${h.locator}-${i}`} className="border border-slate-700 rounded p-3 mt-2"><p className="text-xs text-teal-300">{h.name} · {h.locator}</p><p className="text-sm whitespace-pre-wrap mt-1">{h.text}</p></article>)}</div>}
        <button className="work-primary" onClick={runLocal} disabled={!localText.trim() || (!question.trim() && !requirements.trim())}>Find local candidates</button>
      </> : <>
        <p className="text-sm text-slate-400">{auth.status === "authenticated" ? "Search server-backed documents. Signing in is required." : "Sign in to search server-backed documents."}</p>
        <div className="flex flex-wrap gap-2"><button className="work-button" onClick={() => void loadServerDocs()} disabled={auth.status !== "authenticated" || busy}>{busy ? "Loading…" : "Load server documents"}</button><button className="work-primary" onClick={() => void runServer()} disabled={auth.status !== "authenticated" || busy || (!question.trim() && !requirements.trim())}>Search server passages</button></div>
      </>}
    </section>

    {status && <p role="status" aria-live="polite" className="text-sm text-teal-300">{status}</p>}
    {error && <p role="alert" className="text-sm text-red-300">{error}</p>}

    {results && <section className="work-card space-y-3"><h3 className="font-semibold">Local candidate report</h3><p className="text-xs text-amber-200">Unreviewed · non-authoritative · lexical term overlap only</p>
      {results.map((r) => <article key={r.id} className="border border-slate-700 rounded p-3"><p className="text-sm font-medium">{r.text}</p><p className="text-xs text-slate-400 mt-1">Requires review</p>
        {!r.candidates.length && <p className="text-sm text-slate-400 mt-2">No lexical candidates found.</p>}
        {r.candidates.map((h, i) => <div key={`${h.sha256}-${h.locator}-${i}`} className="border-l-2 border-teal-600 pl-3 mt-2"><p className="text-xs text-teal-300 break-all">{h.name} · {h.locator} · {h.matched.length}/{h.total} terms</p><p className="text-xs text-slate-400">Shared terms: {h.matched.join(", ") || "(none)"}</p><details className="text-sm mt-1"><summary className="cursor-pointer">Read candidate passage</summary><p className="whitespace-pre-wrap break-words mt-1">{h.text}</p></details></div>)}
      </article>)}
    </section>}

    {serverHits && <section className="work-card space-y-3"><h3 className="font-semibold">Server passage candidates</h3><p className="text-xs text-amber-200">Unreviewed · non-authoritative · cited passages only</p>
      {!serverHits.length && <p className="text-sm text-slate-400">No passages matched.</p>}
      {serverHits.map((h, i) => <article key={`${h.document_id}-${h.locator}-${i}`} className="border border-slate-700 rounded p-3"><p className="text-xs text-teal-300 break-all">{h.document_name || h.document_id} · {h.locator}</p><p className="text-sm whitespace-pre-wrap mt-1">{h.text}</p></article>)}
    </section>}

    <div className="flex flex-wrap gap-2 items-center">
      <button className="work-button" onClick={exportReport} disabled={!results && !serverHits}>Export candidate JSON</button>
      <span className="text-xs text-slate-400">Export includes question, requirements, candidates and source locators. It does not record approval.</span>
    </div>
  </div>;
}
