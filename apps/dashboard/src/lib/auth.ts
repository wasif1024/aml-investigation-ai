// Sign-in with the local Keycloak realm: authorization code flow with PKCE (S256).
// The dashboard is a public client, so it holds no secret. The API verifies every token;
// the roles read here only label the page and never grant access.
import vocabulary from "./vocabulary.json";

const SRS_ROLES: readonly string[] = vocabulary.roles;

export const OIDC = {
  issuer: (process.env.NEXT_PUBLIC_OIDC_ISSUER ?? "http://localhost:8180/realms/aml-local").replace(
    /\/$/,
    "",
  ),
  clientId: "aml-dashboard",
};

const SESSION_KEY = "aml.session";
const PENDING_KEY = "aml.pending-login";

export interface Session {
  accessToken: string;
  refreshToken?: string;
  idToken?: string;
  /** Epoch milliseconds. */
  expiresAt: number;
}

interface PendingLogin {
  state: string;
  verifier: string;
  returnTo: string;
}

export function base64url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function randomToken(byteLength = 32): string {
  return base64url(crypto.getRandomValues(new Uint8Array(byteLength)));
}

/** RFC 7636 S256: BASE64URL(SHA256(ASCII(code_verifier))). */
export async function pkceChallenge(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return base64url(new Uint8Array(digest));
}

export function authorizeUrl(options: {
  redirectUri: string;
  state: string;
  challenge: string;
}): string {
  const params = new URLSearchParams({
    client_id: OIDC.clientId,
    response_type: "code",
    scope: "openid",
    redirect_uri: options.redirectUri,
    state: options.state,
    code_challenge: options.challenge,
    code_challenge_method: "S256",
  });
  return `${OIDC.issuer}/protocol/openid-connect/auth?${params}`;
}

/** A same-origin path to come back to after sign-in; anything else falls back to the queue. */
export function safeReturnPath(value: string | null): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.includes("\\")) {
    return "/";
  }
  return value;
}

export function callbackUri(): string {
  return `${window.location.origin}/auth/callback`;
}

export async function beginLogin(returnTo: string): Promise<void> {
  const pending: PendingLogin = {
    state: randomToken(16),
    verifier: randomToken(32),
    returnTo: safeReturnPath(returnTo),
  };
  sessionStorage.setItem(PENDING_KEY, JSON.stringify(pending));
  window.location.assign(
    authorizeUrl({
      redirectUri: callbackUri(),
      state: pending.state,
      challenge: await pkceChallenge(pending.verifier),
    }),
  );
}

interface TokenResponse {
  access_token: string;
  refresh_token?: string;
  id_token?: string;
  expires_in: number;
}

function toSession(body: TokenResponse, now: number): Session {
  if (typeof body.access_token !== "string" || typeof body.expires_in !== "number") {
    throw new Error("Keycloak returned an unexpected token response");
  }
  return {
    accessToken: body.access_token,
    refreshToken: body.refresh_token,
    idToken: body.id_token,
    expiresAt: now + body.expires_in * 1000,
  };
}

async function tokenRequest(form: Record<string, string>): Promise<Session> {
  const response = await fetch(`${OIDC.issuer}/protocol/openid-connect/token`, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ client_id: OIDC.clientId, ...form }),
  });
  if (!response.ok) throw new Error(`Sign-in failed (${response.status})`);
  return toSession((await response.json()) as TokenResponse, Date.now());
}

/** Finish sign-in on the callback page; returns where to go next. */
export async function completeLogin(search: URLSearchParams): Promise<string> {
  const raw = sessionStorage.getItem(PENDING_KEY);
  sessionStorage.removeItem(PENDING_KEY);
  const pending = raw ? (JSON.parse(raw) as PendingLogin) : null;
  const error = search.get("error");
  if (error) throw new Error(`Keycloak refused sign-in: ${error}`);
  const code = search.get("code");
  if (!pending || !code || search.get("state") !== pending.state) {
    throw new Error("This sign-in response does not match a sign-in started here");
  }
  saveSession(
    await tokenRequest({
      grant_type: "authorization_code",
      code,
      redirect_uri: callbackUri(),
      code_verifier: pending.verifier,
    }),
  );
  return safeReturnPath(pending.returnTo);
}

export function saveSession(session: Session): void {
  sessionStorage.setItem(SESSION_KEY, JSON.stringify(session));
}

export function clearSession(): void {
  sessionStorage.removeItem(SESSION_KEY);
}

function storedSession(): Session | null {
  const raw = sessionStorage.getItem(SESSION_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as Session;
  } catch {
    clearSession();
    return null;
  }
}

/** A session with at least 30 seconds left, refreshed if needed; null means sign in. */
export async function currentSession(now = Date.now()): Promise<Session | null> {
  const session = storedSession();
  if (!session) return null;
  if (session.expiresAt - now > 30_000) return session;
  if (!session.refreshToken) {
    clearSession();
    return null;
  }
  try {
    const refreshed = await tokenRequest({
      grant_type: "refresh_token",
      refresh_token: session.refreshToken,
    });
    saveSession(refreshed);
    return refreshed;
  } catch {
    clearSession();
    return null;
  }
}

export function logout(): void {
  const session = storedSession();
  clearSession();
  const params = new URLSearchParams({
    client_id: OIDC.clientId,
    post_logout_redirect_uri: `${window.location.origin}/`,
  });
  if (session?.idToken) params.set("id_token_hint", session.idToken);
  window.location.assign(`${OIDC.issuer}/protocol/openid-connect/logout?${params}`);
}

export interface TokenProfile {
  name: string;
  roles: string[];
}

/** Display only: the signed-in name and SRS roles. The API decides what the person may see. */
export function tokenProfile(accessToken: string): TokenProfile | null {
  const payload = accessToken.split(".")[1];
  if (!payload) return null;
  try {
    const json = atob(payload.replace(/-/g, "+").replace(/_/g, "/"));
    const claims = JSON.parse(new TextDecoder().decode(Uint8Array.from(json, (c) => c.charCodeAt(0))));
    const roles = Array.isArray(claims?.realm_access?.roles) ? claims.realm_access.roles : [];
    return {
      name: String(claims.preferred_username ?? claims.sub ?? "unknown"),
      roles: roles.filter(
        (role: unknown): role is string => typeof role === "string" && SRS_ROLES.includes(role),
      ),
    };
  } catch {
    return null;
  }
}
