import type { NextConfig } from "next";

// The browser calls the API through this origin, so the API needs no CORS rules.
const apiOrigin = (process.env.AML_API_ORIGIN ?? "http://127.0.0.1:8000").replace(/\/$/, "");
const keycloak = new URL(process.env.NEXT_PUBLIC_OIDC_ISSUER ?? "http://localhost:8180/realms/aml-local")
  .origin;
const dev = process.env.NODE_ENV !== "production";

const contentSecurityPolicy = [
  "default-src 'self'",
  // Next.js inlines its bootstrap scripts; development also needs eval for fast refresh.
  `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  `connect-src 'self' ${keycloak}`,
  "img-src 'self' data:",
  "frame-ancestors 'none'",
  "base-uri 'self'",
  `form-action 'self' ${keycloak}`,
].join("; ");

const nextConfig: NextConfig = {
  poweredByHeader: false,
  // Pin the workspace root so a lockfile in a parent folder is never picked up.
  outputFileTracingRoot: import.meta.dirname,
  turbopack: { root: import.meta.dirname },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiOrigin}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: contentSecurityPolicy },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "X-Content-Type-Options", value: "nosniff" },
        ],
      },
    ];
  },
};

export default nextConfig;
