export type Role = "coordinator" | "volunteer";
export type AccountView = Role | "reporter";
export type Config = {apiUrl: string; auth?: {clientId: string; loginUrl: string}};
export type Session = {token: string; groups: Role[]; expires: number; username: string};
export type Case = {id: string; area: string; species: string; status: string; urgency: number; observations?: string; offer_id?: string; requested_help?: string; report_photo?: unknown};
export type Task = {id: string; case_id?: string; volunteer_id?: string; species?: string; count?: number; requested_help?: string; observations?: string; flags?: string[]; area: string; status: string; expires_at: number; location?: [number,number] | null; notes?: string; object_key?: string};
export type Volunteer = {
  id: string; display_name?: string; contact?: string; availability?: number;
  approval: "pending" | "approved" | "suspended";
};
export type Stock = {available: number; reserved: number};
export type Candidate = {resource_id: string; volunteer_id: string; quantity: number; distance_km: number; proximity_km?: number; volunteer_name?: string; score: number; components: Record<string,number>; notes?: string[]};
export type Match = {ranked: Candidate[]; rejected: {resource_id: string; volunteer_id: string; reasons: string[]}[]};
export type Upload = {url: string; fields: Record<string,string>; object_key: string};

declare global {
  interface Window { PAWSHIELD_CONFIG?: Config }
}

export async function api<T>(path: string, role?: AccountView, session?: Session | null, method = "GET", body?: unknown): Promise<T> {
  const config = window.PAWSHIELD_CONFIG;
  if (!config) throw Error("PawShield’s connection settings are unavailable.");
  const headers = new Headers();
  if (body !== undefined) headers.set("Content-Type","application/json");
  if (role && config.auth) headers.set("Authorization","Bearer " + (session?.token ?? ""));
  if (role && !config.auth) headers.set("X-Demo-Actor","demo-" + role);
  const response = await fetch(config.apiUrl + "/api/" + path, {
    method, headers, body: body === undefined ? undefined : JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401 && path !== "accounts/login") throw Error("Sign in again to continue.");
    throw Error(typeof result.detail === "string" ? result.detail : "Unable to complete this request.");
  }
  return result as T;
}

export function stateLabel(state: string) {
  return ({"new":"Needs review","pending_verification":"Awaiting verification","completed":"Verified"} as Record<string,string>)[state] ?? state.replaceAll("_"," ");
}
