import { createContext, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { api, setCsrfToken } from "./api";
import { setUserStorageScope } from "./authStorage";
import { AccessSettings } from "./AccessSettings";
import "./access.css";

export const AuthenticationContext = createContext<any>({ enabled: false, permissions: [] });
export const useAuthentication = () => useContext(AuthenticationContext);

export function AuthenticationGate({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<any>(null);
  const [error, setError] = useState("");
  const [settings, setSettings] = useState(false);
  async function refresh() {
    try {
      const next = await api.authenticationStatus();
      setCsrfToken(next.csrfToken || "");
      setUserStorageScope(next.enabled && next.identity ? next.identity : null, next.legacyDraftOwner === true);
      setStatus(next); setError("");
    } catch (cause) { setError(String(cause)); }
  }
  useEffect(() => {
    void refresh();
    const changed = () => void refresh();
    window.addEventListener("focus", changed);
    window.addEventListener("safari-auth-refresh", changed);
    return () => { window.removeEventListener("focus", changed); window.removeEventListener("safari-auth-refresh", changed); };
  }, []);
  if (error) return <main className="authentication-screen"><h1>Safari Manufacturing</h1><p role="alert">{error}</p><button className="button" onClick={() => void refresh()}>Retry sign-in status</button></main>;
  if (!status) return <main className="authentication-screen"><p>Checking sign-in…</p></main>;
  if (status.enabled && !status.authorized) return <main className="authentication-screen"><h1>Safari Manufacturing</h1>
    <p>{status.authenticated ? `Signed in as ${status.identity.name || status.identity.email}. ${status.message || "An administrator must add your active Team membership."}` : status.configured ? "Sign in with your shared Authentik account." : "Authentik sign-in is awaiting configuration. No unauthenticated access is available."}</p>
    {status.configured && !status.authenticated && <a className="button primary" href={`/api/auth/login?returnTo=${encodeURIComponent("/" + window.location.hash)}`}>Sign in with Authentik</a>}
    {status.authenticated && <button className="button" onClick={() => void api.signOut().then(refresh)}>Sign out of Safari</button>}
    <button className="button" onClick={() => void refresh()}>Check access again</button>
  </main>;
  return <AuthenticationContext.Provider value={status}>
    {status.enabled && <div className="session-bar"><span>Signed in as <strong>{status.name || status.actor}</strong> · {status.roles.join(", ")}</span>
      <div>{status.permissions.includes("access.manage") && <button className="button" onClick={() => setSettings(value => !value)}>{settings ? "Return to workbench" : "Users & permissions"}</button>}
      <button className="button" onClick={() => void api.signOut().then(refresh)}>Sign out of Safari</button></div></div>}
    <div key={status.identity ? `${status.identity.issuer}|${status.identity.sub}` : "legacy-development"}>
      {settings && status.permissions?.includes("access.manage") ? <AccessSettings registryUrl={status.registryUrl} onChanged={() => void refresh()}/> : children}
    </div>
  </AuthenticationContext.Provider>;
}
