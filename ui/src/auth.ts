/*
AI-Model: Big Pickle (big-pickle)
AI-Provider: opencode
AI-Tool: OpenCode subagent
AI-Role: Author (exact version unavailable)
*/
import {csrfHeaders} from "./api";

export type AuthSession = {
  authenticated: true;
  actor_id: string;
  tenant_id: string;
  roles: string[];
  expires_at?: string;
};

export type AuthState =
  | { status: "loading" }
  | { status: "anonymous" }
  | { status: "authenticated"; session: AuthSession }
  | { status: "error"; message: string };

function isString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

export function parseAuthSession(value: unknown): AuthSession {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("Invalid session response.");
  }
  const v = value as Record<string, unknown>;
  if (v.authenticated !== true) throw new Error("Session is not authenticated.");
  if (!isString(v.actor_id)) throw new Error("Session missing actor identity.");
  if (!isString(v.tenant_id)) throw new Error("Session missing tenant identity.");
  if (!Array.isArray(v.roles) || v.roles.some((r) => !isString(r))) {
    throw new Error("Session missing roles.");
  }
  const session: AuthSession = {
    authenticated: true,
    actor_id: v.actor_id,
    tenant_id: v.tenant_id,
    roles: [...v.roles] as string[],
  };
  if (v.expires_at !== undefined) {
    if (!isString(v.expires_at)) throw new Error("Session expiry is invalid.");
    session.expires_at = v.expires_at;
  }
  return session;
}

export async function fetchAuthSession(fetcher: typeof fetch = fetch): Promise<AuthSession | null> {
  const r = await fetcher("/api/v1/auth/session", {
    method: "GET",
    credentials: "same-origin",
    redirect: "error",
    headers: { Accept: "application/json" },
    cache: "no-store",
  });
  if (r.status === 401) return null;
  if (!r.ok) {
    const text = await r.text().catch(() => "");
    throw new Error(text || `Session check failed (${r.status}).`);
  }
  return parseAuthSession(await r.json());
}

export function authLoginUrl(): string {
  return "/api/v1/auth/login";
}

export async function logout(fetcher: typeof fetch = fetch): Promise<void> {
  const r = await fetcher("/api/v1/auth/logout", {
    method: "POST",
    credentials: "same-origin",
    redirect: "error",
    headers: { Accept: "application/json", ...csrfHeaders("POST") },
  });
  if (!r.ok && r.status !== 401) {
    const text = await r.text().catch(() => "");
    throw new Error(text || `Sign-out failed (${r.status}).`);
  }
}
