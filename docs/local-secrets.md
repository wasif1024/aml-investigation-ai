# Local secret handling

NFR-08 is implemented for local development and testing. This project does not use a cloud
secret manager or deploy application services to the cloud.

## Local files

- Copy `.env.example` to `.env`, set local-only values, and run `chmod 600 .env`.
- `.env` and `.env.*` files are ignored by Git and excluded from Docker build contexts.
  `.env.example` is the only tracked environment file and must contain blank secret values.
- Keep database and Keycloak passwords unique to this machine. Do not reuse personal,
  production, or shared credentials.
- The Compose file passes the local database and Keycloak passwords to those containers.
  Anyone with access to the local Docker daemon should be treated as trusted.

`ANTHROPIC_API_KEY` is only needed for an explicitly chosen live-model run; it authorizes an
outbound API call even when the application itself runs locally. `LANGSMITH_API_KEY` is
optional, and tracing remains disabled by default.

## Checks

Run `make secrets-check` or `make check`. The check verifies that:

- environment files other than `.env.example` are not tracked and the ignore rules work;
- `.env.example` contains the expected secret variable names with empty values;
- an existing local `.env` has no group or world permissions on POSIX systems; and
- Docker build contexts exclude local environment files.

The check never reads or prints `.env` values. CI runs without the local `.env` and does not
need application or model credentials. Compose fails when its required local passwords are
missing.

If a credential is exposed, revoke or rotate it at its issuing service before updating `.env`.
Editing the local file does not invalidate a previously exposed credential.
