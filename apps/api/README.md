# API (FastAPI)

The only HTTP entry point for people. Mounts the services and checks the role on every route
(NFR-06, NFR-07).

Status: the UI-01 queue route is implemented (`aml_api`) and the dashboard's queue page uses
it. Other routes are pending.

## Run it locally

`make api` (that is, `uv run python -m aml_api --demo`) serves the API on `127.0.0.1:8000`
and, if the case store at `.local/cases.sqlite` is empty, loads the seeded demo cases. Tokens
are checked against the local realm's signing keys (`AML_OIDC_ISSUER`, default
`http://localhost:8180/realms/aml-local`), so `make up` must be running; there is no
development bypass. `--as-of 2026-04-01` fixes the clock for reproducible case ages.

## Authentication

`KeycloakTokenVerifier` accepts a bearer access token only if it is RS256-signed by the
realm (keys from its JWKS), unexpired, from the configured issuer, issued to the
`aml-dashboard` client (`azp`), and names a subject. Roles come from `realm_access.roles`;
anything that is not one of the six SRS roles is ignored, so access is denied by default.

## Case queue (UI-01)

`GET /api/cases` filters by `state`, `owner`, `unassigned`, `typology`, `min_age_days` and
`max_age_days`, sorts `oldest` (default) or `newest` first, and returns the matching cases with
counts by state, typology and owner over exactly those cases. Age is whole days since the
case's first alert.

| Role | Queue access |
| --- | --- |
| L2 senior investigator, MLRO, auditor | every case |
| L1 investigator | only cases assigned to them; another owner or `unassigned` is refused |
| Governance officer, platform admin, no SRS role | refused (no case-content access) |

The response carries case IDs, states, owners, typologies, ages and alert counts; no customer
names or identifiers.

`load_demo_cases` fills a case store from the seeded synthetic dataset, using the draft
detection rules as the M1 evaluation does; production detection runs only approved rules.
