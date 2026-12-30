// src/components/Compiler.tsx
import React, { useState } from "react";
import { demoCompilePlan, demoCompileSql } from "../api";
import type { MappingIn, StepIn } from "../api";

interface Props {
  mapping: MappingIn | null;
  steps: StepIn[];
}

export default function Compiler({ mapping, steps }: Props) {
  const [loading, setLoading] = useState(false);
  const [pythonResult, setPythonResult] = useState<any>(null);
  const [sqlResult, setSqlResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  const runPython = async () => {
    if (!mapping) return;
    setLoading(true); setError(null);
    try {
      const r = await demoCompilePlan(mapping, steps);
      setPythonResult(r);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  const runSql = async () => {
    if (!mapping) return;
    setLoading(true); setError(null);
    try {
      const r = await demoCompileSql(mapping, steps, mapping.source_artifact || "source", "postgres");
      setSqlResult(r);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  if (!mapping) {
    return (
      <div className="space-y-4">
        <h2 className="text-lg font-semibold">Compiler (§19)</h2>
        <p className="text-sm text-slate-400">No mapping loaded. Create one in the Mapping tab first.</p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <h2 className="text-lg font-semibold">Compiler (§19)</h2>
      <div role="note" className="rounded border border-amber-700/60 bg-amber-950/30 px-3 py-2 text-sm text-amber-200">
        demo-unverified — this screen calls the explicitly unverified demo compile routes. Governed <code>/api/v1/compile</code> and <code>/api/v1/compile-sql</code> require a server-recorded Control approval and are not available from this screen yet.
      </div>
      <div className="flex gap-2">
        <button onClick={runPython} disabled={loading || steps.length === 0}
          className="px-4 py-2 bg-blue-600 rounded hover:bg-blue-700 disabled:opacity-50">
          Demo compile → Python plan (unverified)
        </button>
        <button onClick={runSql} disabled={loading || steps.length === 0}
          className="px-4 py-2 bg-cyan-600 rounded hover:bg-cyan-700 disabled:opacity-50">
          Demo compile → SQL SELECT (unverified)
        </button>
      </div>

      {error && (
        <pre className="bg-red-900/30 border border-red-700 rounded p-3 text-sm text-red-300 overflow-x-auto">
          {error}
        </pre>
      )}

      {pythonResult && (
        <div className="space-y-2">
          <h3 className="font-medium">Demo Compiled Plan <span className="text-amber-300">({String(pythonResult.approval || "unverified")})</span></h3>
          <pre className="bg-slate-800/50 border border-slate-700 rounded p-3 overflow-x-auto text-sm">
            {JSON.stringify(pythonResult, null, 2)}
          </pre>
        </div>
      )}

      {sqlResult && (
        <div className="space-y-2">
          <h3 className="font-medium">Demo SQL SELECT <span className="text-amber-300">({String(sqlResult.approval || "unverified")})</span></h3>
          <pre className="bg-slate-800/50 border border-slate-700 rounded p-3 overflow-x-auto text-sm font-mono">
            {sqlResult.sql}
          </pre>
        </div>
      )}
    </div>
  );
}
