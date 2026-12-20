import type { AccountView, Config, Session } from "@/lib/api";

type Auth = NonNullable<Config["auth"]>;
const pendingKey = "pawshield-oauth-request";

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
  const payload = token.split(".")[1].replaceAll("-","+").replaceAll("_","/");
  const claims = JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(payload),char=>char.charCodeAt(0))));
  return {role:pending.role,session:{
    token, groups: claims["cognito:groups"] ?? [], expires: claims.exp*1000,
    username: claims["cognito:username"] ?? "PawShield user",
  }};
}

export function signOut(auth: Auth) {
  sessionStorage.removeItem(pendingKey);
  location.assign(auth.loginUrl + "/logout?" + new URLSearchParams({client_id:auth.clientId,logout_uri:callback()}));
}
