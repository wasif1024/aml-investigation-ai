# Local development setup

The local infrastructure uses Docker Compose, PostgreSQL, and Keycloak. The application
services are not yet integrated, so NFR-16's full-stack one-command acceptance remains open.
From the repository root,
prepare the ignored `.env` file and start the services:

```bash
cp .env.example .env
chmod 600 .env
# Set POSTGRES_PASSWORD and KEYCLOAK_ADMIN_PASSWORD in .env.
make up
```

`make up` waits for Compose services and the local OIDC discovery endpoint. Keycloak imports
the `aml-local` realm from `config/keycloak/aml-local-realm.json` on startup.

## Realm roles

The realm seeds the six human role IDs required by the SRS:

| Keycloak role ID | SRS role |
| --- | --- |
| `l1_investigator` | L1 investigator |
| `l2_senior_investigator` | L2 senior investigator |
| `mlro` | MLRO (compliance officer) |
| `governance_officer` | Governance officer |
| `platform_admin` | Platform admin |
| `auditor` | Auditor |

The realm also defines the `aml-dashboard` public OIDC client for `http://localhost:3000`,
with authorization-code flow and PKCE S256. User registration and direct-grant password
flow are disabled. No users or passwords are seeded; create local test users in the Keycloak
admin console and assign roles there.

The local bootstrap administrator is `admin`; its password comes from `KEYCLOAK_ADMIN_PASSWORD`
in `.env`. This is a local development credential, not an application user. Realm role
provisioning is in place; application login, API authorization checks, and agent service
identity wiring remain separate work.
