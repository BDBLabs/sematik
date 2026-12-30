// src/components/MappingEditor.tsx
import React, { useRef, useState } from "react";
import { mappingDigest, loadFixture } from "../api";
import { readStructuralCheck, STRUCTURAL_CHECK_DISCLAIMER } from "../mappingStatus";
import type { MappingIn, StepIn, Row } from "../api";

interface Props {
  rows: Row[];
  mapping: MappingIn | null;
  setMapping: (m: MappingIn) => void;
  steps: StepIn[];
  setSteps: (s: StepIn[]) => void;
}

type StructuralStatus = "idle" | "checking" | "complete" | "incomplete" | "error";

interface StructuralState {
  status: StructuralStatus;
  problems: string[];
  digest: string | null;
  error: string | null;
}

const IDLE_STRUCTURAL: StructuralState = {
  status: "idle",
  problems: [],
  digest: null,
  error: null,
};

export default function MappingEditor({ mapping, setMapping, steps, setSteps }: Props) {
  const [loading, setLoading] = useState(false);
  const [structural, setStructural] = useState<StructuralState>(IDLE_STRUCTURAL);
  const structuralRequest = useRef(0);

  const invalidateStructural = () => {
    structuralRequest.current += 1;
    setStructural(IDLE_STRUCTURAL);
  };

  const loadDemo = async () => {
    setLoading(true);
    invalidateStructural();
    try {
      const m = await loadFixture("demo-mapping") as any;
      setMapping(m);
      const s = await loadFixture("demo-steps") as any[];
      setSteps(s);
    } catch (e) {
      alert(`Failed: ${e}`);
    } finally {
      setLoading(false);
    }
  };

  const updateMapping = (patch: Partial<MappingIn>) => {
    setMapping({ source_artifact: "", canonical_concept: "", ...(mapping || {}), ...patch });
    // Any edit changes the mapping content, so a previous structural result is stale.
    invalidateStructural();
  };

  const updateLevel = (i: number, field: string, value: string) => {
    if (!mapping) return;
    const levels = [...(mapping.levels || [])];
    levels[i] = { ...levels[i], [field]: value };
    updateMapping({ levels });
  };

  const addLevel = () => {
    if (!mapping) return;
    const levels = [...(mapping.levels || [])];
    levels.push({ level: levels.length + 1, kind: "", statement: "" });
    updateMapping({ levels });
  };

  const checkStructural = async () => {
    if (!mapping || structural.status === "checking") return;
    const requestId = ++structuralRequest.current;
    setStructural({ ...IDLE_STRUCTURAL, status: "checking" });
    try {
      // The API owns structural checks; this result is never governance approval.
      const result = await mappingDigest(mapping);
      if (requestId !== structuralRequest.current) return; // mapping changed mid-check
      const check = readStructuralCheck(result);
      if (!check) throw new Error("Mapping digest response did not include structural completeness fields.");
      setStructural({
        status: check.kind,
        problems: check.problems.length > 0 ? check.problems : check.kind === "incomplete" ? ["Structural check returned no reason"] : [],
        digest: check.digest || null,
        error: null,
      });
    } catch (e: unknown) {
      if (requestId !== structuralRequest.current) return;
      setStructural({
        ...IDLE_STRUCTURAL,
        status: "error",
        error: e instanceof Error ? e.message : String(e),
      });
    }
  };

  if (!mapping) {
    return (
      <div className="space-y-4">
        <h2 className="text-lg font-semibold">Mapping Editor</h2>
        <button onClick={loadDemo} disabled={loading}
          className="px-4 py-2 bg-blue-600 rounded hover:bg-blue-700">
          {loading ? "Loading…" : "Load synthetic demo mapping (unverified)"}
        </button>
        <p className="text-sm text-slate-400">
          Or build manually — fill out the form below. Demo fixtures are synthetic and unverified; their approval-like labels are not governance approval.
        </p>
        <button onClick={checkStructural} disabled={!mapping}
          className="px-4 py-2 bg-blue-600 rounded opacity-50 cursor-not-allowed">
          Check structural completeness
        </button>
        <p className="text-sm text-slate-400">
          Load or build a mapping to enable the structural completeness check.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex justify-between items-center">
        <h2 className="text-lg font-semibold">Mapping Editor (§13)</h2>
        <button onClick={loadDemo} disabled={loading}
          className="px-3 py-1 bg-slate-700 rounded hover:bg-slate-600 text-sm">
          Reset to synthetic demo
        </button>
      </div>

      {(mapping.approved_by || mapping.approval_ref) && (
        <p role="note" className="rounded border border-amber-700/60 bg-amber-950/30 px-3 py-2 text-sm text-amber-200">
          Display-only demo labels (not governance approval): approved_by={mapping.approved_by || "—"}, approval_ref={mapping.approval_ref || "—"}.
        </p>
      )}

      {/* Core fields */}
      <div className="grid grid-cols-2 gap-4">
        <input type="text" placeholder="Source artifact"
          value={mapping.source_artifact}
          onChange={(e) => updateMapping({ source_artifact: e.target.value })}
          className="bg-slate-800 border border-slate-700 rounded px-3 py-2" />
        <input type="text" placeholder="Canonical concept"
          value={mapping.canonical_concept || ""}
          onChange={(e) => updateMapping({ canonical_concept: e.target.value })}
          className="bg-slate-800 border border-slate-700 rounded px-3 py-2" />
        <input type="text" placeholder="Target artifact"
          value={mapping.target_artifact || ""}
          onChange={(e) => updateMapping({ target_artifact: e.target.value })}
          className="bg-slate-800 border border-slate-700 rounded px-3 py-2" />
        <input type="text" placeholder="Version"
          value={mapping.version || ""}
          onChange={(e) => updateMapping({ version: e.target.value })}
          className="bg-slate-800 border border-slate-700 rounded px-3 py-2" />
      </div>

      {/* Non-authoritative mapping metadata (approval-by fields are never editable here) */}
      <div className="grid grid-cols-2 gap-4">
        <input type="text" placeholder="Evidence refs (comma-separated, structural only)"
          value={(mapping.evidence_refs || []).join(", ")}
          onChange={(e) => updateMapping({ evidence_refs: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })}
          className="bg-slate-800 border border-slate-700 rounded px-3 py-2" />
        <input type="text" placeholder="Golden plan digest (structural input only)"
          value={mapping.golden_plan_digest || ""}
          onChange={(e) => updateMapping({ golden_plan_digest: e.target.value })}
          className="bg-slate-800 border border-slate-700 rounded px-3 py-2" />
      </div>

      {/* Confidence */}
      <div className="flex gap-2 items-center">
        <label className="text-sm">Confidence:</label>
        <input type="number" min="0" max="1" step="0.01"
          value={mapping.confidence?.overall ?? 1.0}
          onChange={(e) => updateMapping({ confidence: { ...(mapping.confidence || {}), overall: parseFloat(e.target.value) || 0 }})}
          className="w-16 bg-slate-800 border border-slate-700 rounded px-2 py-1" />
        <label className="text-sm">Drivers (comma-separated):</label>
        <input type="text"
          value={(mapping.confidence?.drivers || []).join(", ")}
          onChange={(e) => updateMapping({ confidence: { ...(mapping.confidence || {}), overall: mapping.confidence?.overall ?? 1.0, drivers: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) }})}
          className="flex-1 bg-slate-800 border border-slate-700 rounded px-2 py-1 text-sm" />
        <label className="flex items-center gap-1 text-sm">
          <input type="checkbox"
            checked={mapping.confidence?.calibrated ?? true}
            onChange={(e) => updateMapping({ confidence: { ...(mapping.confidence || {}), overall: mapping.confidence?.overall ?? 1.0, calibrated: e.target.checked }})}
          />
          Calibrated
        </label>
      </div>

      {/* Seven levels */}
      <div>
        <h3 className="font-medium mb-2">Seven Semantic Levels (§13)</h3>
        <div className="space-y-2">
          {(mapping.levels || []).map((lv, i) => (
            <div key={i} className="flex gap-2 items-start">
              <input type="number" min="1" max="7"
                value={lv.level}
                onChange={(e) => updateLevel(i, "level", e.target.value)}
                className="w-12 bg-slate-800 border border-slate-700 rounded px-1 py-1" />
              <input type="text" placeholder="kind"
                value={lv.kind || ""}
                onChange={(e) => updateLevel(i, "kind", e.target.value)}
                className="w-24 bg-slate-800 border border-slate-700 rounded px-1 py-1 text-sm" />
              <input type="text" placeholder="statement"
                value={lv.statement || ""}
                onChange={(e) => updateLevel(i, "statement", e.target.value)}
                className="flex-1 bg-slate-800 border border-slate-700 rounded px-2 py-1 text-sm" />
            </div>
          ))}
        </div>
        <button onClick={addLevel}
          className="mt-2 px-3 py-1 bg-slate-700 rounded hover:bg-slate-600 text-sm">
          + Add level
        </button>
      </div>

      {/* Steps */}
      <div>
        <h3 className="font-medium mb-2">Transformation Steps</h3>
        <div className="space-y-1">
          {steps.map((s, i) => (
            <div key={i} className="font-mono text-sm bg-slate-800/50 rounded p-2">
              {s.op}({JSON.stringify(s.args)})
            </div>
          ))}
        </div>
      </div>

      {/* Structural completeness — never governance approval */}
      <section className="border border-slate-700 rounded p-3 space-y-2">
        <h3 className="font-medium">Structural completeness check (not approval)</h3>
        <p className="text-sm text-slate-400">{STRUCTURAL_CHECK_DISCLAIMER}</p>
        <div className="flex items-center gap-3 flex-wrap">
          <button
            onClick={checkStructural}
            disabled={!mapping || structural.status === "checking"}
            aria-busy={structural.status === "checking"}
            className="px-4 py-2 bg-blue-600 rounded hover:bg-blue-700 disabled:opacity-50"
          >
            {structural.status === "checking"
              ? "Checking structural completeness…"
              : structural.status === "idle"
                ? "Check structural completeness"
                : "Re-check structural completeness"}
          </button>
          {structural.status === "complete" && (
            <span role="status" className="text-sm text-teal-300">
              Structurally complete — not governance approval{structural.digest ? ` — digest ${structural.digest.slice(0, 12)}…` : ""}
            </span>
          )}
          {structural.status === "incomplete" && (
            <span role="status" className="text-sm text-red-400">
              Structural problems found — not compilable until resolved.
            </span>
          )}
          {structural.status === "error" && (
            <span role="alert" className="text-sm text-red-400">Structural check failed.</span>
          )}
        </div>

        {structural.status === "incomplete" && (
          <ul role="alert" className="text-sm text-red-300 space-y-1">
            {structural.problems.map((p, i) => <li key={i}>• {p}</li>)}
          </ul>
        )}
        {structural.status === "error" && structural.error && (
          <pre role="alert" className="bg-red-900/30 border border-red-700 rounded p-2 text-sm text-red-300 overflow-x-auto">
            {structural.error}
          </pre>
        )}
      </section>
    </div>
  );
}
