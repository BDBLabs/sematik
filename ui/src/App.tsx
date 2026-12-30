// src/App.tsx — main layout with tab navigation
import React, {useCallback, useEffect, useState} from "react";
import {health} from "./api";
import {fetchAuthSession, type AuthState} from "./auth";
import {parseProject, type Project} from "./project";
import KnowledgeLibrary from "./components/KnowledgeLibrary";
import DocumentLibrary from "./components/DocumentLibrary";
import CorpusWorkbench from "./components/CorpusWorkbench";
import CloudProjects from "./components/CloudProjects";
import Workspace from "./components/Workspace";
import Analysis from "./components/Analysis";
import DataUpload from "./components/DataUpload";
import Profiler from "./components/Profiler";
import MappingEditor from "./components/MappingEditor";
import Compiler from "./components/Compiler";
import Executor from "./components/Executor";
import Reconciler from "./components/Reconciler";
import EntropyPane from "./components/EntropyPane";
import CandidateRelationships from "./components/CandidateRelationships";

type TopTab = "workspace" | "projects" | "library" | "corpus" | "analysis" | "advanced";
type LibraryView = "server" | "local";
type AdvancedTab = "upload" | "profile" | "mapping" | "compile" | "execute" | "reconcile" | "entropy" | "candidates" | "local-documents";

const TOP_NAV: {id: TopTab; label: string}[] = [
  {id: "workspace", label: "Workspace"},
  {id: "projects", label: "Projects"},
  {id: "library", label: "Knowledge Library"},
  {id: "corpus", label: "Corpus"},
  {id: "analysis", label: "Analysis"},
  {id: "advanced", label: "Advanced conversion"},
];

const ADVANCED_NAV: {id: AdvancedTab; label: string; desc: string}[] = [
  {id: "upload", label: "Data Upload", desc: "Upload source rows or load the fixture"},
  {id: "profile", label: "Profiler", desc: "Profile columns and view discovery hypotheses"},
  {id: "mapping", label: "Mapping", desc: "Create and inspect an approved Mapping (§13)"},
  {id: "compile", label: "Compiler", desc: "Compile to Python plan + SQL SELECT (§19)"},
  {id: "execute", label: "Executor", desc: "Run conversion, view lineage & manifest (§29)"},
  {id: "reconcile", label: "Reconciler", desc: "Population + record reconciliation (§30)"},
  {id: "entropy", label: "Entropy", desc: "Semantic entropy & uncertainty (§76)"},
  {id: "candidates", label: "FK Candidates", desc: "Heuristic FK relationships (§12)"},
  {id: "local-documents", label: "Local document tools", desc: "Original local project/document workspace"},
];

function initialTopTab(): TopTab {
  if (typeof window === "undefined") return "workspace";
  const params = new URLSearchParams(window.location.search);
  const requested = params.get("tab");
  if (TOP_NAV.some((n) => n.id === requested)) return requested as TopTab;
  const legacy = params.get("view");
  if (legacy === "server") return "library";
  return "workspace";
}

export default function App() {
  const [tab, setTab] = useState<TopTab>(initialTopTab);
  const [libraryView, setLibraryView] = useState<LibraryView>(() => typeof window !== "undefined" && new URLSearchParams(window.location.search).get("view") === "local" ? "local" : "server");
  const [advancedTab, setAdvancedTab] = useState<AdvancedTab>("upload");
  const [online, setOnline] = useState(false);
  const [auth, setAuth] = useState<AuthState>({status: "loading"});

  const refreshAuth = useCallback(() => {
    setAuth({status: "loading"});
    fetchAuthSession().then((session) => setAuth(session ? {status: "authenticated", session} : {status: "anonymous"})).catch((e) => setAuth({status: "error", message: e instanceof Error ? e.message : String(e)}));
  }, []);

  useEffect(() => { health().then(() => setOnline(true)).catch(() => setOnline(false)); }, []);
  useEffect(() => { refreshAuth(); }, [refreshAuth]);

  // Shared state that flows through the conversion lifecycle
  const [rows, setRows] = useState<any[]>([]);
  const [currentMapping, setCurrentMapping] = useState<any>(null);
  const [currentSteps, setCurrentSteps] = useState<any[]>([]);
  const [execResult, setExecResult] = useState<any>(null);
  const [profileResults, setProfileResults] = useState<Record<string, any>>({});

  // Shared state for the explicit local project snapshot used by Projects.
  const [projectName, setProjectName] = useState("Untitled project");
  const [projectDocs, setProjectDocs] = useState<any[]>([]);
  const [requirements, setRequirements] = useState("");
  const [question, setQuestion] = useState("");
  const [active, setActive] = useState<"search" | "compare">("search");
  const [workspaceVersion, setWorkspaceVersion] = useState(0);
  const [projectMessage, setProjectMessage] = useState("");
  const [projectError, setProjectError] = useState("");
  const [previewKey, setPreviewKey] = useState("");

  function projectSnapshot(): Project {
    return {schemaVersion: 1, kind: "sematik-local-project", name: projectName, documents: projectDocs, requirements, query: question, active};
  }
  function restoreProject(p: Project) {
    setProjectName(p.name); setProjectDocs(p.documents); setRequirements(p.requirements); setQuestion(p.query); setActive(p.active); setWorkspaceVersion((v) => v + 1);
  }
  function saveProject() {
    setProjectError(""); setProjectMessage("");
    try {
      const text = JSON.stringify(projectSnapshot());
      if (new TextEncoder().encode(text).length > 32 * 1024 * 1024) throw new Error("Project exceeds file size limit");
      const blob = new Blob([text], {type: "application/json"});
      const url = URL.createObjectURL(blob); const a = document.createElement("a");
      a.href = url; a.download = "sematik-project.json"; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
      setProjectMessage("Project download requested. Keep the file in an authorized location.");
    } catch (e) { setProjectError(e instanceof Error ? e.message : String(e)); }
  }
  function newProject() {
    if ((projectDocs.length || requirements.trim() || projectName !== "Untitled project") && !window.confirm("Clear the current project snapshot? Save a project file first if you need to keep it.")) return;
    setWorkspaceVersion((v) => v + 1); setProjectName("Untitled project"); setProjectDocs([]); setRequirements(""); setQuestion(""); setActive("search"); setProjectMessage(""); setProjectError("");
  }
  async function openProjectFile(file: File | undefined) {
    if (!file) return;
    setProjectError(""); setProjectMessage("");
    try {
      if ((projectDocs.length || requirements.trim() || projectName !== "Untitled project") && !window.confirm("Replace the current project snapshot? Save a project file first if you need to keep it.")) return;
      restoreProject(parseProject(await file.text()));
      setProjectMessage("Project opened. Review the restored snapshot before relying on it.");
    } catch (e) { setProjectError(e instanceof Error ? e.message : String(e)); }
  }

  function navigate(next: TopTab) {
    setTab(next);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.set("tab", next);
      if (next === "library") url.searchParams.set("view", libraryView);
      window.history.replaceState({}, "", url.toString());
    }
  }

  function switchLibraryView(view: LibraryView) {
    setLibraryView(view);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.set("tab", "library"); url.searchParams.set("view", view);
      window.history.replaceState({}, "", url.toString());
    }
  }

  return (
    <div className="min-h-screen bg-slate-900 text-slate-100">
      <header className="bg-slate-950 border-b border-slate-700 px-5 md:px-8 py-5 flex items-center justify-between">
        <div className="flex items-center gap-3"><span aria-hidden="true" className="w-9 h-9 rounded-lg bg-teal-400 text-slate-950 grid place-items-center font-bold">S</span><div><h1 className="text-xl font-semibold tracking-tight">Sematik</h1><p className="text-xs text-slate-400">Institutional workbench</p></div></div>
        <span className={`text-xs px-2 py-1 rounded ${online ? "bg-green-900/30 text-green-400" : "bg-red-900/30 text-red-400"}`}>
          {online ? "API reachable" : "API unavailable"}
        </span>
      </header>

      <div className="md:flex min-h-[calc(100vh-85px)]">
        <nav aria-label="Workspace navigation" className="bg-slate-950 border-b md:border-b-0 md:border-r border-slate-700 p-3 flex md:flex-col md:w-60 md:shrink-0 overflow-x-auto gap-1">
          {TOP_NAV.map((item) => (
            <button key={item.id} onClick={() => navigate(item.id)} aria-current={tab === item.id ? "page" : undefined} className={`work-nav md:whitespace-nowrap ${tab === item.id ? "work-nav-active" : ""}`}>{item.label}</button>
          ))}
        </nav>

        <main className="p-4 md:p-8 max-w-screen-2xl mx-auto w-full min-w-0">
          {tab === "workspace" && <Workspace auth={auth} onRefreshAuth={refreshAuth} onNavigate={navigate} />}

          {tab === "projects" && <div className="space-y-5">
            <header><p className="text-xs uppercase tracking-widest text-teal-300">Projects</p><h2 className="text-3xl font-semibold mt-2">Projects</h2><p className="text-slate-400 mt-1">Projects are explicit, user-saved snapshots of local extracted text and metadata. They are not governed records and do not grant authority or approval.</p></header>
            <section className="work-card space-y-3">
              <div className="flex flex-wrap gap-2 items-end">
                <label className="flex-1 min-w-[200px] text-sm">Project name<input aria-label="Project name" className="work-input mt-1" maxLength={120} value={projectName} onChange={(e) => setProjectName(e.target.value)} /></label>
                <button className="work-primary" disabled={!projectName.trim()} onClick={saveProject}>Save project</button>
                <label className="work-button cursor-pointer">Open project<input aria-label="Open project" type="file" accept=".json" className="block text-xs max-w-44 mt-1" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; void openProjectFile(f); }} /></label>
                <button className="work-button" onClick={newProject}>New project</button>
              </div>
              <p className="text-sm text-slate-400">Save includes {projectDocs.length} source document(s), requirements and the recorded question. Original files are not included; keep authorized originals separately.</p>
              {projectMessage && <p role="status" className="text-sm text-teal-300">{projectMessage}</p>}
              {projectError && <p role="alert" className="text-sm text-red-300">{projectError}</p>}
            </section>
            <section className="work-card space-y-2">
              <h3 className="font-semibold">Preview key explanation</h3>
              <p className="text-sm text-slate-400">Hosted project storage is a restricted preview. Paste a preview access key below to connect; it is sent as an Authorization header to the existing /api/v1/projects endpoints. Use synthetic or approved test data only. The key is not stored in the browser or URL. Local project files remain available without a key.</p>
              <label className="block text-sm max-w-xl">Preview access key<input type="password" autoComplete="off" spellCheck={false} aria-label="Preview access key" className="work-input mt-1" value={previewKey} onChange={(e) => setPreviewKey(e.target.value.trim())} /></label>
              {!previewKey && <p className="text-sm text-amber-200">Enter a preview access key to use hosted project actions. Local Save/Open/New above remain available.</p>}
            </section>
            <CloudProjects snapshot={projectSnapshot} restore={restoreProject} disabled={!previewKey} workspaceVersion={workspaceVersion} setParentBusy={() => {}} />
          </div>}

          {tab === "library" && <div className="space-y-5">
            <div className="work-subnav" aria-label="Knowledge Library views">
              <button className={`work-nav-sub ${libraryView === "server" ? "work-nav-sub-active" : ""}`} onClick={() => switchLibraryView("server")}>Server-backed library</button>
              <button className={`work-nav-sub ${libraryView === "local" ? "work-nav-sub-active" : ""}`} onClick={() => switchLibraryView("local")}>Local document tools</button>
            </div>
            {libraryView === "server" ? <DocumentLibrary auth={auth} onRefreshAuth={refreshAuth} /> : <KnowledgeLibrary />}
          </div>}

          {tab === "corpus" && <div className="space-y-4"><header><p className="text-xs uppercase tracking-widest text-teal-300">Corpus</p><h2 className="text-3xl font-semibold mt-2">Local Corpus review</h2><p className="text-sm text-slate-400">Untrusted, local AH Corpus viewer. A finding here is not an approval or authoritative determination.</p></header><CorpusWorkbench /></div>}

          {tab === "analysis" && <Analysis auth={auth} />}

          {tab === "advanced" && <div className="space-y-5">
            <header><p className="text-xs uppercase tracking-widest text-teal-300">Advanced conversion</p><h2 className="text-3xl font-semibold mt-2">Conversion engineering tools</h2><p className="text-sm text-slate-400">These tools require a configured server identity provider. API reachability does not imply authorization. Compile and execute here use explicitly unverified demo routes with synthetic data (<code>demo-unverified</code>); governed conversion requires a server-recorded Control approval and is not available from this screen yet.</p></header>
            <div className="work-subnav" role="tablist" aria-label="Advanced conversion tools">
              {ADVANCED_NAV.map((t) => (
                <button key={t.id} role="tab" aria-selected={advancedTab === t.id} title={t.desc} onClick={() => setAdvancedTab(t.id)} className={`work-nav-sub ${advancedTab === t.id ? "work-nav-sub-active" : ""}`}>{t.label}</button>
              ))}
            </div>
            {advancedTab === "upload" && <DataUpload rows={rows} setRows={setRows} />}
            {advancedTab === "profile" && <Profiler rows={rows} results={profileResults} setResults={setProfileResults} />}
            {advancedTab === "mapping" && <MappingEditor rows={rows} mapping={currentMapping} setMapping={setCurrentMapping} steps={currentSteps} setSteps={setCurrentSteps} />}
            {advancedTab === "compile" && <Compiler mapping={currentMapping} steps={currentSteps} />}
            {advancedTab === "execute" && <Executor mapping={currentMapping} steps={currentSteps} rows={rows} result={execResult} setResult={setExecResult} />}
            {advancedTab === "reconcile" && <Reconciler rows={rows} execResult={execResult} />}
            {advancedTab === "entropy" && <EntropyPane profileResults={profileResults} />}
            {advancedTab === "candidates" && <CandidateRelationships rows={rows} />}
            {advancedTab === "local-documents" && <KnowledgeLibrary />}
          </div>}
        </main>
      </div>
    </div>
  );
}
