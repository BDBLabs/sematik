/*
AI-Model: Big Pickle (big-pickle)
AI-Provider: opencode
AI-Tool: OpenCode subagent
AI-Role: Author (exact version unavailable)
*/
import {useEffect, useState} from "react";
import {type AuthState} from "../auth";
import {listCloud, type CloudMeta} from "../cloudProjects";
import {listDocuments, type ServerDocument} from "../documents";
import SignIn from "./SignIn";

type Props = {
  auth: AuthState;
  onRefreshAuth: () => void;
  onNavigate: (tab: "workspace" | "projects" | "library" | "corpus" | "analysis" | "advanced") => void;
};

type LoadState<T> = { status: "idle" | "loading" | "ready" | "error"; data?: T; error?: string };

export default function Workspace({auth, onRefreshAuth, onNavigate}: Props) {
  const [docs, setDocs] = useState<LoadState<ServerDocument[]>>({ status: "idle" });
  const [projects, setProjects] = useState<LoadState<CloudMeta[]>>({ status: "idle" });
  const [previewKey, setPreviewKey] = useState("");

  useEffect(() => {
    if (auth.status !== "authenticated") { setDocs({ status: "idle" }); return; }
    let cancelled = false;
    setDocs({ status: "loading" });
    listDocuments().then((data) => { if (!cancelled) setDocs({ status: "ready", data }); }).catch((e) => { if (!cancelled) setDocs({ status: "error", error: e instanceof Error ? e.message : String(e) }); });
    return () => { cancelled = true; };
  }, [auth.status]);

  function loadProjects() {
    if (!/^[A-Za-z0-9_-]{43}$/.test(previewKey)) { setProjects({ status: "error", error: "Enter a valid preview access key to load project metadata." }); return; }
    setProjects({ status: "loading" });
    listCloud(previewKey).then((data) => setProjects({ status: "ready", data })).catch((e) => setProjects({ status: "error", error: e instanceof Error ? e.message : String(e) }));
  }

  const readyDocs = docs.status === "ready" ? docs.data || [] : [];
  const failedDocs = readyDocs.filter((d) => d.status === "failed");
  const processingDocs = readyDocs.filter((d) =>
    d.status === "uploaded" || d.status === "extracting" || d.status === "processing");

  return <div className="space-y-5">
    <header>
      <p className="text-xs uppercase tracking-widest text-teal-300">Workspace</p>
      <h2 className="text-3xl font-semibold mt-2">Sematik workspace</h2>
      <p className="text-slate-400 mt-1">Real data only. This page shows session status and counts loaded from configured services; it does not invent activity or review outcomes.</p>
    </header>

    <SignIn auth={auth} onRefresh={onRefreshAuth} />

    <section className="grid md:grid-cols-3 gap-4">
      <button className="work-card text-left hover:border-teal-500 transition" onClick={() => onNavigate("projects")}>
        <p className="text-xs text-slate-400">Projects</p>
        <p className="text-2xl font-semibold mt-2">{projects.status === "ready" ? (projects.data?.length ?? 0) : "—"}</p>
        <p className="text-sm text-slate-400 mt-1">{projects.status === "ready" ? "Projects loaded from preview storage." : "Open Projects to connect with a preview key."}</p>
      </button>
      <button className="work-card text-left hover:border-teal-500 transition" onClick={() => onNavigate("library")}>
        <p className="text-xs text-slate-400">Knowledge documents</p>
        <p className="text-2xl font-semibold mt-2">{docs.status === "ready" ? readyDocs.length : "—"}</p>
        <p className="text-sm text-slate-400 mt-1">
          {auth.status !== "authenticated" ? "Sign in to load server-backed documents." :
            docs.status === "loading" ? "Loading documents…" :
            docs.status === "error" ? "Could not load documents." :
            `${processingDocs.length} processing · ${failedDocs.length} failed`}
        </p>
      </button>
      <button className="work-card text-left hover:border-teal-500 transition" onClick={() => onNavigate("corpus")}>
        <p className="text-xs text-slate-400">Local corpus review</p>
        <p className="text-2xl font-semibold mt-2">Local</p>
        <p className="text-sm text-slate-400 mt-1">Corpus review stays on this device until an explicit server-backed flow is used.</p>
      </button>
    </section>

    <section className="work-card space-y-3">
      <h3 className="font-semibold">Service status</h3>
      <div className="text-sm space-y-2">
        <p><span className="text-slate-400">Authentication:</span> {auth.status === "authenticated" ? "Signed in" : auth.status === "anonymous" ? "Not signed in" : auth.status === "loading" ? "Checking…" : "Error"}</p>
        <p><span className="text-slate-400">Documents:</span> {auth.status !== "authenticated" ? "Sign in to check." : docs.status === "loading" ? "Loading…" : docs.status === "ready" ? `Loaded ${readyDocs.length} document record(s).` : docs.status === "error" ? docs.error : "Not loaded."}</p>
        <p><span className="text-slate-400">Projects:</span> {projects.status === "ready" ? `Loaded ${projects.data?.length ?? 0} project record(s) from preview storage.` : projects.status === "loading" ? "Loading…" : projects.status === "error" ? projects.error : "Not loaded. Preview storage requires an access key."}</p>
      </div>
      {docs.status === "error" && auth.status === "authenticated" && <p role="alert" className="text-sm text-red-300">{docs.error}</p>}
      {docs.status === "ready" && failedDocs.length > 0 && (
        <div className="text-sm text-amber-200">
          <p>{failedDocs.length} document(s) need attention (failed extraction).</p>
        </div>
      )}
      <div className="flex flex-wrap gap-2 items-end">
        <label className="text-sm min-w-[220px] flex-1">Preview access key (for project count only)
          <input type="password" autoComplete="off" spellCheck={false} className="work-input mt-1" value={previewKey} onChange={(e) => setPreviewKey(e.target.value.trim())} aria-label="Preview access key for project count" />
        </label>
        <button className="work-button" onClick={loadProjects} disabled={projects.status === "loading"}>{projects.status === "loading" ? "Loading…" : "Load project count"}</button>
      </div>
    </section>

    <section className="work-card space-y-2">
      <h3 className="font-semibold">What you can do</h3>
      <ul className="text-sm text-slate-300 list-disc pl-5 space-y-1">
        <li><button className="underline text-teal-300" onClick={() => onNavigate("library")}>Knowledge Library</button>: upload and search server-backed documents when signed in.</li>
        <li><button className="underline text-teal-300" onClick={() => onNavigate("corpus")}>Corpus</button>: review local AH Corpus findings on this device.</li>
        <li><button className="underline text-teal-300" onClick={() => onNavigate("analysis")}>Analysis</button>: record a question and gather cited local candidates; results are unreviewed.</li>
        <li><button className="underline text-teal-300" onClick={() => onNavigate("projects")}>Projects</button>: save/open explicit project snapshots using the existing preview storage key flow.</li>
        <li><button className="underline text-teal-300" onClick={() => onNavigate("advanced")}>Advanced conversion</button>: existing conversion engineering tools (unchanged).</li>
      </ul>
    </section>
  </div>;
}
