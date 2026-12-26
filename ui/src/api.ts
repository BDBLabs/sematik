// src/api.ts — lightweight fetch wrapper for the sematik API
const BASE = import.meta.env.DEV ? "http://localhost:8000" : "";

export async function api<T>(path: string, body?: unknown): Promise<T> {
  const opts: RequestInit = {
    headers: { "Content-Type": "application/json" },
  };
  if (body !== undefined) { opts.method = "POST"; opts.body = JSON.stringify(body); }
  else { opts.method = "GET"; }
  const r = await fetch(`${BASE}${path}`, opts);
  if (!r.ok) {
    const txt = await r.text();
    throw new Error(`API ${r.status}: ${txt}`);
  }
  return r.json() as Promise<T>;
}

// Credentials-aware fetch helper for session-backed endpoints. Unlike api<T>,
// it preserves HTTP status and does not assume JSON bodies.
export interface ApiFetchOptions extends Omit<RequestInit, "credentials"> {
  redirect?: RequestRedirect;
}

const CSRF_COOKIE = "sematik_csrf";
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function readCookie(name: string): string {
  if (typeof document === "undefined") return "";
  for (const part of document.cookie.split(";")) {
    const [rawName, ...rest] = part.trim().split("=");
    if (rawName !== name) continue;
    try { return decodeURIComponent(rest.join("=")); }
    catch { return rest.join("="); }
  }
  return "";
}

// Session auth requires the CSRF token on unsafe methods. The token is a
// non-HttpOnly cookie; it is never placed in URLs, localStorage or logs.
export function csrfHeaders(method: string | undefined, headers?: Record<string, string>): Record<string, string> {
  const result: Record<string, string> = {...(headers ?? {})};
  if (method && UNSAFE_METHODS.has(method.toUpperCase())) {
    const token = readCookie(CSRF_COOKIE);
    if (token) result["X-CSRF-Token"] = token;
  }
  return result;
}

export async function apiFetch(path: string, options: ApiFetchOptions = {}): Promise<Response> {
  const { headers, redirect, ...rest } = options;
  return fetch(`${BASE}${path}`, {
    ...rest,
    headers: { Accept: "application/json", ...csrfHeaders(rest.method, headers as Record<string, string> | undefined) },
    credentials: "same-origin",
    redirect: redirect ?? "error",
  });
}

export interface Row { [k: string]: unknown }
export interface MappingIn {
  source_artifact: string;
  canonical_concept: string;
  target_artifact?: string;
  confidence?: { overall: number; drivers?: string[]; calibrated?: boolean };
  levels?: LevelIn[];
  approved_by?: string;
  approval_ref?: string;
  version?: string;
  evidence_refs?: string[];
  golden_plan_digest?: string;
  rule_refs?: string[];
  domain_pack?: string;
  id?: string | null;
}
export interface LevelIn { level: number; kind: string; statement: string; context?: Record<string, unknown> }
export interface StepIn { op: string; args: Record<string, unknown> }

export const health = () => api<{status: string}>("/api/v1/health");
export const loadFixture = (name: string) =>
  api<unknown>(`/api/v1/fixture/${name}`);
export const profileColumn = (name: string, values: unknown[]) =>
  api<Record<string, unknown>>("/api/v1/profile", { name, values });
export const getHypotheses = (name: string, values: unknown[]) =>
  api<any[]>("/api/v1/hypotheses", { name, values });
export const getCandidates = (tables: Record<string, Row[]>) =>
  api<any[]>("/api/v1/candidates", { tables });
export const mappingDigest = (m: MappingIn) =>
  api<Record<string, unknown>>("/api/v1/mapping/digest", m);
export const compilePlan = (m: MappingIn, steps: StepIn[]) =>
  api<Record<string, unknown>>("/api/v1/compile", { mapping: m, steps });
export const compileSql = (m: MappingIn, steps: StepIn[], sourceTable: string, dialect = "postgres") =>
  api<Record<string, unknown>>("/api/v1/compile-sql", { mapping: m, steps, source_table: sourceTable, dialect });
export const executePlan = (payload: { mapping: MappingIn; steps: StepIn[]; rows: Row[]; require_golden?: boolean; golden?: any[] }) =>
  api<Record<string, unknown>>("/api/v1/execute", payload);

// Explicitly unverified synthetic demo routes. The server labels these
// responses "demo-unverified"; they are never governed approvals.
export const demoCompilePlan = (m: MappingIn, steps: StepIn[]) =>
  api<Record<string, unknown>>("/api/v1/demo/compile", { mapping: m, steps });
export const demoCompileSql = (m: MappingIn, steps: StepIn[], sourceTable: string, dialect = "postgres") =>
  api<Record<string, unknown>>("/api/v1/demo/compile-sql", { mapping: m, steps, source_table: sourceTable, dialect });
export const demoExecutePlan = (payload: { mapping: MappingIn; steps: StepIn[]; rows: Row[]; require_golden?: boolean; golden?: any[] }) =>
  api<Record<string, unknown>>("/api/v1/demo/execute", { ...payload, synthetic: true });
export const popRecon = (rows: Row[], outputs: Row[], sk: string, tk: string) =>
  api<Record<string, unknown>>("/api/v1/reconcile/population", { rows, outputs, source_key: sk, target_key: tk });
export const recRecon = (rows: Row[], outputs: Row[], sk: string, tk: string, numericPairs: [string, string][]) =>
  api<Record<string, unknown>>("/api/v1/reconcile/records", { rows, outputs, source_key: sk, target_key: tk, numeric_pairs: numericPairs });
export const exportCsv = (rows: Row[], filename: string) => {
  const cols = [...new Set(rows.flatMap((r) => Object.keys(r)))];
  const lines = [
    cols.join(","),
    ...rows.map((r) => cols.map((c) => {
      const v = r[c];
      const s = v === null || v === undefined ? "" : String(v);
      return s.includes(",") || s.includes('"') || s.includes("\n")
        ? `"${s.replace(/"/g, '""')}"` : s;
    }).join(",")),
  ];
  const blob = new Blob([lines.join("\n")], { type: "text/csv" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = filename;
  a.click(); URL.revokeObjectURL(url);
};
export const exportJson = (data: unknown, filename: string) => {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = filename;
  a.click(); URL.revokeObjectURL(url);
};
export const conceptEntropy = (hyps: any[]) =>
  api<{ entropy: number } | { detail: string }>("/api/v1/entropy/concept", hyps);
export const semanticEntropy = (hyps: any[]) =>
  api<{ entropy: number } | { detail: string }>("/api/v1/entropy/semantic", hyps);
export const semanticEntropyFlagged = (hyps: any[]) =>
  api<{ entropy: number; warnings: string[] }>("/api/v1/entropy/semantic-flagged", hyps);
