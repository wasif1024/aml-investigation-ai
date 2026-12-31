# Dashboard (Next.js)

Queues, case workspace, approvals, governance and audit views. Covers UI-01 to UI-05.

Status: the UI-01 case queue page is built. The case workspace (UI-02), approval center
(UI-03), governance center (UI-04) and audit viewer (UI-05) are pending.

## Run it locally

```bash
make up          # PostgreSQL and Keycloak
make api         # the API on 127.0.0.1:8000, with the five seeded demo cases
make dashboard   # this app on http://localhost:3000
```

Sign in with a Keycloak user from the `aml-local` realm. No users are seeded: create one in
the Keycloak admin console and give it a realm role (see
[local development](../../docs/local-development.md)).

## Case queue (UI-01)

`/` lists the cases from `GET /api/cases`. Filters for state, typology, owner (or unassigned
only), minimum and maximum age in days, and sort order are kept in the page URL under the
API's own parameter names, so a filtered view can be bookmarked or shared. The panels show
counts by state, typology and owner over exactly the matching cases, as the API returns them;
clicking a count narrows the filter. The page reports how long the API call took (NFR-03
budget: page load under 2 seconds on the demo data).

What a person sees is decided by the API, not the page: an L1 investigator gets only their own
cases, L2, MLRO and auditor get every case, and other roles get the API's refusal message.

## Sign-in and security

- Authorization code flow with PKCE (S256) against the `aml-dashboard` public client; the app
  holds no client secret. The `state` value is checked on return, and the return path must be
  on this origin.
- Tokens live in `sessionStorage` for the tab and are refreshed shortly before expiry; a
  refused refresh or a 401 from the API signs the person out.
- The roles shown next to the name are read from the token for display only. Every request
  carries the bearer token, and the API verifies it (signature, issuer, expiry, `azp`).
- The browser calls the API through this origin (`/api/*` is proxied to `AML_API_ORIGIN`,
  default `http://127.0.0.1:8000`), so the API needs no CORS rules.
- Every page is sent with a Content Security Policy that allows connections only to this
  origin and the Keycloak origin, plus `frame-ancestors 'none'` and `Referrer-Policy:
  no-referrer`.

| Variable | Default |
| --- | --- |
| `NEXT_PUBLIC_OIDC_ISSUER` | `http://localhost:8180/realms/aml-local` |
| `AML_API_ORIGIN` | `http://127.0.0.1:8000` |

## Checks

`npm run check` (or `make check-dashboard` from the root) runs the TypeScript check, the
Vitest unit tests (filters, PKCE against the RFC 7636 example, session refresh, return-path
checks) and a production build; CI runs the same. `src/lib/vocabulary.json` holds the case
states, typologies, roles and input limits the page offers, and
`tests/test_dashboard_queue.py` checks it against the case service, the detection rules and
the API schema.
