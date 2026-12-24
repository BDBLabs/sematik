/*
AI-Model: Big Pickle (big-pickle)
AI-Provider: opencode
AI-Tool: OpenCode subagent
AI-Role: Author (exact version unavailable)
*/
import {apiFetch, csrfHeaders} from "./api";

export type DocumentStatus = "uploaded" | "extracting" | "processing" | "ready" | "failed" | "unknown";

export type ServerDocument = {
  document_id: string;
  name: string;
  size: number;
  sha256: string;
  status: DocumentStatus;
  version: number;
  revision: number;
  passage_count: number;
  error?: string;
};

export type PassageHit = {
  document_id: string;
  document_name?: string;
  locator: string;
  text: string;
  snippet?: string;
};

function isObject(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}
function asString(value: unknown, field: string): string {
  if (typeof value !== "string" || !value.trim()) throw new Error(`Document response missing ${field}.`);
  return value;
}
function asNumber(value: unknown, field: string, min = 0): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < min) throw new Error(`Document response has invalid ${field}.`);
  return value;
}
function asStatus(value: unknown): DocumentStatus {
  return value === "uploaded" || value === "extracting" || value === "processing"
    || value === "ready" || value === "failed" ? value : "unknown";
}

export function parseServerDocument(value: unknown): ServerDocument {
  if (!isObject(value)) throw new Error("Invalid document record.");
  const doc: ServerDocument = {
    document_id: asString(value.document_id, "document_id"),
    name: asString(value.name, "name"),
    size: asNumber(value.size, "size"),
    sha256: asString(value.sha256, "sha256"),
    status: asStatus(value.status),
    version: asNumber(value.version, "version", 1),
    revision: asNumber(value.revision, "revision", 1),
    // List responses omit the passage count; upload/search include it.
    passage_count: value.passage_count === undefined
      ? 0 : asNumber(value.passage_count, "passage_count"),
  };
  const detail = typeof value.error === "string" && value.error.trim() ? value.error
    : typeof value.error_code === "string" && value.error_code.trim() ? value.error_code : "";
  if (detail) doc.error = detail;
  return doc;
}

export function parseDocumentList(value: unknown): ServerDocument[] {
  const items = Array.isArray(value)
    ? value
    : isObject(value) && Array.isArray(value.documents)
      ? value.documents
      : null;
  if (!items) throw new Error("Invalid document list response.");
  return items.map(parseServerDocument);
}

export function parsePassageHits(value: unknown, fallbackDocumentId?: string): PassageHit[] {
  const wrapped = isObject(value) ? value : null;
  const items = Array.isArray(value)
    ? value
    : wrapped && Array.isArray(wrapped.passages)
      ? wrapped.passages
      : wrapped && Array.isArray(wrapped.results)
        ? wrapped.results
        : null;
  if (!items) throw new Error("Invalid passage response.");
  const wrapperId = wrapped && typeof wrapped.document_id === "string" ? wrapped.document_id : "";
  return items.map((item) => {
    if (!isObject(item)) throw new Error("Invalid passage record.");
    const hit: PassageHit = {
      document_id: asString(item.document_id || wrapperId || fallbackDocumentId, "document_id"),
      locator: asString(item.locator, "locator"),
      // Cross-document search returns a bounded snippet, not full passage text.
      text: asString(item.text || item.snippet, "text"),
    };
    if (typeof item.document_name === "string" && item.document_name) hit.document_name = item.document_name;
    if (typeof item.snippet === "string" && item.snippet) hit.snippet = item.snippet;
    return hit;
  });
}

async function request(path: string, init: RequestInit): Promise<Response> {
  return apiFetch(path, {...init, cache: "no-store"});
}

async function errorFor(response: Response, fallback: string): Promise<Error> {
  const text = await response.text().catch(() => "");
  const detail = text.trim();
  if (response.status === 401) return new Error("Sign in required. Your session may have expired.");
  if (response.status === 403) return new Error("Access denied for this action.");
  if (response.status === 404) return new Error("Document not found. Refresh the list.");
  if (response.status === 409) return new Error(detail || "Document changed. Refresh and retry.");
  if (response.status === 503) return new Error(detail || "Document service unavailable. Storage or identity may not be configured.");
  return new Error(detail || `${fallback} (${response.status}).`);
}

export async function listDocuments(): Promise<ServerDocument[]> {
  const r = await request("/api/v1/documents", { method: "GET", headers: { Accept: "application/json" } });
  if (!r.ok) throw await errorFor(r, "Could not load documents");
  return parseDocumentList(await r.json());
}

export async function uploadDocument(file: File, onProgress?: (pct: number) => void): Promise<ServerDocument> {
  const body = new FormData();
  body.append("file", file);
  const response: Response = await new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/v1/documents");
    xhr.withCredentials = true;
    const headers = csrfHeaders("POST", {Accept: "application/json"});
    for (const [name, value] of Object.entries(headers)) xhr.setRequestHeader(name, value);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onerror = () => reject(new Error("Upload failed due to a network error."));
    xhr.onload = () => resolve(new Response(xhr.responseText, { status: xhr.status, headers: { "Content-Type": xhr.getResponseHeader("Content-Type") || "application/json" } }));
    xhr.send(body);
  });
  if (!response.ok) throw await errorFor(response, "Upload failed");
  return parseServerDocument(await response.json());
}

export async function searchDocumentPassages(documentId: string, q: string): Promise<PassageHit[]> {
  const params = new URLSearchParams({ q });
  const r = await request(`/api/v1/documents/${encodeURIComponent(documentId)}/passages?${params.toString()}`, { method: "GET", headers: { Accept: "application/json" } });
  if (!r.ok) throw await errorFor(r, "Search failed");
  return parsePassageHits(await r.json(), documentId);
}

export async function searchAllPassages(q: string): Promise<PassageHit[]> {
  const params = new URLSearchParams({ q });
  const r = await request(`/api/v1/documents/search?${params.toString()}`, { method: "GET", headers: { Accept: "application/json" } });
  if (!r.ok) throw await errorFor(r, "Search failed");
  return parsePassageHits(await r.json());
}

export async function retryDocument(documentId: string, revision: number): Promise<ServerDocument> {
  const params = new URLSearchParams({ revision: String(revision) });
  const r = await request(`/api/v1/documents/${encodeURIComponent(documentId)}/retry?${params.toString()}`, { method: "POST", headers: { Accept: "application/json" } });
  if (!r.ok) throw await errorFor(r, "Retry failed");
  return parseServerDocument(await r.json());
}

export async function deleteDocument(documentId: string, revision: number): Promise<void> {
  const params = new URLSearchParams({ revision: String(revision) });
  const r = await request(`/api/v1/documents/${encodeURIComponent(documentId)}?${params.toString()}`, { method: "DELETE", headers: { Accept: "application/json" } });
  if (!r.ok) throw await errorFor(r, "Delete failed");
}

export function downloadDocumentUrl(documentId: string): string {
  return `/api/v1/documents/${encodeURIComponent(documentId)}/download`;
}

export function statusLabel(status: DocumentStatus): string {
  switch (status) {
    case "uploaded": return "Uploaded";
    case "extracting": return "Extracting";
    case "processing": return "Processing";
    case "ready": return "Ready";
    case "failed": return "Failed";
    default: return "Unknown";
  }
}
