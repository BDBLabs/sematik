/*
AI-Model: Big Pickle (big-pickle)
AI-Provider: opencode
AI-Tool: OpenCode subagent
AI-Role: Author (exact version unavailable)
*/
import {authLoginUrl, logout, type AuthState} from "../auth";

type Props = {
  auth: AuthState;
  onRefresh: () => void;
};

export default function SignIn({auth, onRefresh}: Props) {
  async function signOut() {
    try {
      await logout();
    } finally {
      onRefresh();
    }
  }

  return <section className="work-card space-y-3" aria-label="Sign-in status">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h3 className="font-semibold">Identity</h3>
        <p className="text-sm text-slate-400">Server-backed actions use your configured identity provider session. No credentials or tokens are stored in this browser app.</p>
      </div>
      {auth.status === "authenticated" ? (
        <button className="work-button" onClick={() => void signOut()}>Sign out</button>
      ) : auth.status === "anonymous" || auth.status === "error" ? (
        <a className="work-primary inline-block" href={authLoginUrl()}>Sign in</a>
      ) : null}
    </div>

    {auth.status === "loading" && <p role="status" className="text-sm text-slate-400">Checking session…</p>}
    {auth.status === "anonymous" && <p role="status" className="text-sm text-amber-200">Not signed in. You can still use local corpus review and local document tools.</p>}
    {auth.status === "error" && <p role="alert" className="text-sm text-red-300">{auth.message}</p>}
    {auth.status === "authenticated" && (
      <div className="text-sm text-slate-300 space-y-1">
        <p><span className="text-slate-400">Signed in as:</span> <span className="break-all">{auth.session.actor_id}</span></p>
        <p><span className="text-slate-400">Tenant:</span> <span className="break-all">{auth.session.tenant_id}</span></p>
        <p><span className="text-slate-400">Roles:</span> {auth.session.roles.length ? auth.session.roles.join(", ") : "(none reported)"}</p>
        {auth.session.expires_at && <p><span className="text-slate-400">Session expires:</span> {auth.session.expires_at}</p>}
      </div>
    )}
  </section>;
}
