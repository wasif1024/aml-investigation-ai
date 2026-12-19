# CI/CD architecture

## Principles

- Pull requests and pushes to `main` run the same formatting, linting, and test gate.
- Releases are immutable: each release is built from a `v*` tag or an explicitly selected tag.
- Phase 1 is packaged as `aml-phase1` and distributed as a GitHub release artifact.
- Infrastructure and application deployment remain separate until the API, dashboard, and Azure target are implemented.
- Production is represented by a protected GitHub environment, allowing approval rules and future deployment secrets.

## Continuous integration

The [CI workflow](../.github/workflows/ci.yml) runs:

1. Checkout.
2. Install the pinned `uv` toolchain.
3. Restore dependencies from `uv.lock`.
4. Run formatting, linting, local secret-hygiene checks, and tests.
5. Run the deterministic Phase 1 evaluation.
6. Build the Phase 1 package.
7. Upload the package as a workflow artifact.

## Continuous delivery

The [CD workflow](../.github/workflows/cd.yml) runs for `v*` tags or manual dispatch of an existing tag:

1. Checkout the exact release tag.
2. Re-run the complete quality gate.
3. Build the package deterministically.
4. Upload the package artifact.
5. Publish or verify the GitHub release.

## Future deployment stages

When services are ready, add isolated deployment stages behind the existing `production` environment:

- Build and publish container images by immutable digest.
- Deploy PostgreSQL migrations first.
- Deploy backend services.
- Run smoke and security checks.
- Deploy the dashboard only after backend health checks pass.
- Promote an Azure or other approved runtime between environments.

No cloud credentials are stored in this repository. Deployment credentials should use GitHub OIDC and a protected environment.
The current local-only application setup does not require deployment credentials in CI.
