import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  OIDC,
  authorizeUrl,
  base64url,
  currentSession,
  pkceChallenge,
  safeReturnPath,
  saveSession,
  tokenProfile,
} from "./auth";

class MemoryStorage {
  private items = new Map<string, string>();
  getItem(key: string) {
    return this.items.get(key) ?? null;
  }
  setItem(key: string, value: string) {
    this.items.set(key, value);
  }
  removeItem(key: string) {
    this.items.delete(key);
  }
}

beforeEach(() => {
  vi.stubGlobal("sessionStorage", new MemoryStorage());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("PKCE", () => {
  it("matches the RFC 7636 appendix B example", async () => {
    expect(await pkceChallenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")).toBe(
      "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
    );
  });

  it("encodes base64url without padding", () => {
    expect(base64url(new Uint8Array([251, 255, 191]))).toBe("-_-_");
    expect(base64url(new Uint8Array([1]))).toBe("AQ");
  });

  it("asks Keycloak for a code with an S256 challenge", () => {
    const url = new URL(
      authorizeUrl({ redirectUri: "http://localhost:3000/auth/callback", state: "s1", challenge: "c1" }),
    );
    expect(`${url.origin}${url.pathname}`).toBe(`${OIDC.issuer}/protocol/openid-connect/auth`);
    expect(Object.fromEntries(url.searchParams)).toEqual({
      client_id: "aml-dashboard",
      response_type: "code",
      scope: "openid",
      redirect_uri: "http://localhost:3000/auth/callback",
      state: "s1",
      code_challenge: "c1",
      code_challenge_method: "S256",
    });
  });
});

describe("return path after sign-in", () => {
  it("keeps same-origin paths only", () => {
    expect(safeReturnPath("/?state=New")).toBe("/?state=New");
    for (const value of [null, "", "https://evil.example/", "//evil.example", "/\\evil.example", "x"]) {
      expect(safeReturnPath(value)).toBe("/");
    }
  });
});

describe("session", () => {
  it("returns a session with time left without calling Keycloak", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    saveSession({ accessToken: "a", refreshToken: "r", expiresAt: 100_000 });
    expect(await currentSession(0)).toMatchObject({ accessToken: "a" });
    expect(fetch).not.toHaveBeenCalled();
  });

  it("refreshes a session about to expire", async () => {
    const fetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ access_token: "b", refresh_token: "r2", expires_in: 300 })),
    );
    vi.stubGlobal("fetch", fetch);
    saveSession({ accessToken: "a", refreshToken: "r", expiresAt: 10_000 });
    expect(await currentSession(0)).toMatchObject({ accessToken: "b", refreshToken: "r2" });
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe(`${OIDC.issuer}/protocol/openid-connect/token`);
    expect(Object.fromEntries(init.body as URLSearchParams)).toEqual({
      client_id: "aml-dashboard",
      grant_type: "refresh_token",
      refresh_token: "r",
    });
  });

  it("signs out when the refresh is refused", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 400 })));
    saveSession({ accessToken: "a", refreshToken: "r", expiresAt: 10_000 });
    expect(await currentSession(0)).toBeNull();
    expect(sessionStorage.getItem("aml.session")).toBeNull();
  });

  it("has no session without a stored one", async () => {
    expect(await currentSession(0)).toBeNull();
  });
});

describe("token profile", () => {
  const encode = (claims: object) =>
    `x.${base64url(new TextEncoder().encode(JSON.stringify(claims)))}.y`;

  it("reads the name and roles for display", () => {
    expect(
      tokenProfile(encode({ sub: "u1", preferred_username: "lena", realm_access: { roles: ["mlro", 7, "offline_access"] } })),
    ).toEqual({ name: "lena", roles: ["mlro"] });
  });

  it("tolerates a malformed token", () => {
    expect(tokenProfile("not-a-token")).toBeNull();
    expect(tokenProfile("x.%%%.y")).toBeNull();
  });
});
