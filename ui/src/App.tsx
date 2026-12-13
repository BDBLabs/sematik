// src/App.tsx — main layout with tab navigation
import React, { useEffect, useState } from "react";
import { health } from "./api";
import KnowledgeLibrary from "./components/KnowledgeLibrary";
import CorpusWorkbench from "./components/CorpusWorkbench";
import DataUpload from "./components/DataUpload";
import Profiler from "./components/Profiler";
import MappingEditor from "./components/MappingEditor";
import Compiler from "./components/Compiler";
import Executor from "./components/Executor";
import Reconciler from "./components/Reconciler";
import EntropyPane from "./components/EntropyPane";
import CandidateRelationships from "./components/CandidateRelationships";

type Tab = "library" | "corpus" | "upload" | "profile" | "mapping" | "compile" | "execute" | "reconcile" | "entropy" | "candidates";

const TABS: { id: Tab; label: string; desc: string }[] = [
  { id: "upload", label: "Data Upload", desc: "Upload source rows or load the fixture" },
  { id: "profile", label: "Profiler", desc: "Profile columns and view discovery hypotheses" },
  { id: "mapping", label: "Mapping", desc: "Create and inspect an approved Mapping (§13)" },
  { id: "compile", label: "Compiler", desc: "Compile to Python plan + SQL SELECT (§19)" },
  { id: "execute", label: "Executor", desc: "Run conversion, view lineage & manifest (§29)" },
  { id: "reconcile", label: "Reconciler", desc: "Population + record reconciliation (§30)" },
  { id: "entropy", label: "Entropy", desc: "Semantic entropy & uncertainty (§76)" },
  { id: "candidates", label: "FK Candidates", desc: "Heuristic FK relationships (§12)" },
];

export default function App() {
  const [tab, setTab] = useState<Tab>("corpus");
  const [online, setOnline] = useState(false);

  useEffect(() => {
    health().then(() => setOnline(true)).catch(() => setOnline(false));
  }, []);

  // Shared state that flows through the lifecycle
  const [rows, setRows] = useState<any[]>([]);
  const [currentMapping, setCurrentMapping] = useState<any>(null);
  const [currentSteps, setCurrentSteps] = useState<any[]>([]);
  const [execResult, setExecResult] = useState<any>(null);
  const [profileResults, setProfileResults] = useState<Record<string, any>>({});

  return (
    <div className="min-h-screen bg-slate-900 text-slate-100">
      <header className="bg-slate-950 border-b border-slate-700 px-5 md:px-8 py-5 flex items-center justify-between">
        <div className="flex items-center gap-3"><span aria-hidden="true" className="w-9 h-9 rounded-lg bg-teal-400 text-slate-950 grid place-items-center font-bold">S</span><div><h1 className="text-xl font-semibold tracking-tight">Sematik</h1><p className="text-xs text-slate-400">Institutional workbench</p></div></div>
        <span className={`text-xs px-2 py-1 rounded ${online ? "bg-green-900/30 text-green-400" : "bg-red-900/30 text-red-400"}`}>
          {online ? "API reachable" : "API unavailable"}
        </span>
      </header>

      <div className="md:flex min-h-[calc(100vh-85px)]"><nav aria-label="Workspace navigation" className="bg-slate-950 border-b md:border-b-0 md:border-r border-slate-700 p-3 flex md:flex-col md:w-56 md:shrink-0 overflow-x-auto gap-1">
        <button onClick={() => setTab("library")} className={`px-3 py-3 text-left rounded font-semibold border-l-2 ${tab === "library" ? "border-teal-400 text-teal-300 bg-teal-950/40" : "border-transparent text-slate-400"}`}>Document library</button>
        <button onClick={() => setTab("corpus")} className={`px-3 py-3 text-left rounded font-semibold border-l-2 ${tab === "corpus" ? "border-teal-400 text-teal-300 bg-teal-950/40" : "border-transparent text-slate-400"}`}>Corpus</button>
        <span className="md:mt-5 self-center md:self-start text-xs text-slate-400 px-3 whitespace-nowrap">CONVERSION</span>
        {TABS.map((t) => (
          <button
            key={t.id}
            onClick={() => setTab(t.id)}
            className={`px-3 py-3 text-left text-sm font-medium border-l-2 rounded transition ${
              tab === t.id
                ? "border-blue-400 text-blue-300 bg-slate-800"
                : "border-transparent text-slate-400 hover:text-slate-200 hover:border-slate-600"
            }`}
            title={t.desc}
          >
            {t.label}
          </button>
        ))}
      </nav>

      <main className="p-4 md:p-8 max-w-screen-2xl mx-auto w-full min-w-0">
        <div hidden={tab !== "corpus"}><CorpusWorkbench /></div>
        <div hidden={tab !== "library"}><KnowledgeLibrary /></div>
        {tab !== "corpus" && tab !== "library" && <p className="text-sm text-slate-400 mb-5">Conversion tools require a configured server identity provider. API reachability does not imply authorization.</p>}
        {tab === "upload" && <DataUpload rows={rows} setRows={setRows} />}
        {tab === "profile" && <Profiler rows={rows} results={profileResults} setResults={setProfileResults} />}
        {tab === "mapping" && (
          <MappingEditor
            rows={rows}
            mapping={currentMapping}
            setMapping={setCurrentMapping}
            steps={currentSteps}
            setSteps={setCurrentSteps}
          />
        )}
        {tab === "compile" && <Compiler mapping={currentMapping} steps={currentSteps} />}
        {tab === "execute" && <Executor mapping={currentMapping} steps={currentSteps} rows={rows} result={execResult} setResult={setExecResult} />}
        {tab === "reconcile" && <Reconciler rows={rows} execResult={execResult} />}
        {tab === "entropy" && <EntropyPane profileResults={profileResults} />}
        {tab === "candidates" && <CandidateRelationships rows={rows} />}
      </main>
      </div>
    </div>
  );
}
