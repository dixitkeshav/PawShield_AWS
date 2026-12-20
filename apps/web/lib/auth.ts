import type { AccountView, Config, Session } from "@/lib/api";

type Auth = NonNullable<Config["auth"]>;
const pendingKey = "pawshield-oauth-request";
const sessionKey = "pawshield-session";

export function readSession(): Session | null {
  try {
    const stored = JSON.parse(sessionStorage.getItem(sessionKey) ?? "null");
    if (typeof stored?.token === "string" && typeof stored.username === "string" &&
        Array.isArray(stored.groups) && typeof stored.expires === "number" && stored.expires > Date.now()) {
      return stored;
    }
    sessionStorage.removeItem(sessionKey);
  } catch {
    // The session can still be used in memory when browser storage is unavailable.
  }
  return null;
}

function base64url(bytes: Uint8Array) {
  return btoa(String.fromCharCode(...bytes)).replaceAll("+","-").replaceAll("/","_").replace(/=+$/, "");
}

function callback() {
  return location.origin + "/";
}

export async function signIn(auth: Auth, role: AccountView) {
  const state = base64url(crypto.getRandomValues(new Uint8Array(24)));
  const verifier = base64url(crypto.getRandomValues(new Uint8Array(48)));
  const digest = await crypto.subtle.digest("SHA-256",new TextEncoder().encode(verifier));
  sessionStorage.setItem(pendingKey,JSON.stringify({state,verifier,role}));
  const query = new URLSearchParams({
    client_id:auth.clientId, redirect_uri:callback(), response_type:"code", scope:"openid",
    state, code_challenge:base64url(new Uint8Array(digest)), code_challenge_method:"S256", prompt:"login",
  });
  location.assign(auth.loginUrl + "/oauth2/authorize?" + query);
}

export async function finishSignIn(auth: Auth, query: URLSearchParams): Promise<{session: Session; role: AccountView}> {
  const pending = JSON.parse(sessionStorage.getItem(pendingKey) ?? "null");
  sessionStorage.removeItem(pendingKey);
  history.replaceState(null,"",callback());
  const code = query.get("code");
  if (!code || !pending || pending.state !== query.get("state")) {
    throw Error("Sign-in did not complete. Choose a role to try again.");
  }
  const body = new URLSearchParams({
    grant_type:"authorization_code", client_id:auth.clientId, code,
    redirect_uri:callback(), code_verifier:pending.verifier,
  });
  const response = await fetch(auth.loginUrl + "/oauth2/token",{method:"POST",body});
  if (!response.ok) throw Error("Could not finish sign-in. Choose a role to try again.");
  const {id_token:token} = await response.json();
  return {role:pending.role,session:sessionFromToken(token)};
}

export function sessionFromToken(token: string): Session {
  const payload = token.split(".")[1].replaceAll("-","+").replaceAll("_","/");
  const claims = JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(payload),char=>char.charCodeAt(0))));
  const session: Session = {
    token, groups: claims["cognito:groups"] ?? [], expires: claims.exp*1000,
    username: claims["cognito:username"] ?? "PawShield user",
  };
  try {sessionStorage.setItem(sessionKey,JSON.stringify(session));} catch {}
  return session;
}

export function signOut(auth: Auth) {
  sessionStorage.removeItem(sessionKey);
  sessionStorage.removeItem(pendingKey);
  location.assign(auth.loginUrl + "/logout?" + new URLSearchParams({client_id:auth.clientId,logout_uri:callback()}));
}
