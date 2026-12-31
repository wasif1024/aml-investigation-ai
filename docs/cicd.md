# CI/CD architecture

## Principles

- Pull requests and pushes to `main` run the same formatting, linting, and test gate.
- Releases are immutable: each release is built from a `v*` tag or an explicitly selected tag.
- Phase 1 is packaged as `aml-phase1` and distributed as a GitHub release artifact.
- No application deployment target is currently selected; local development is the supported runtime.
- The CI workflow needs no application or model credentials.

## Continuous integration

The [CI workflow](../.github/workflows/ci.yml) runs:

1. Checkout.
2. Install the pinned `uv` toolchain.
3. Restore dependencies from `uv.lock`.
4. Run formatting, linting, local secret-hygiene checks, and tests.
5. Run the deterministic Phase 1 evaluation.
6. In a parallel job, type-check, unit-test and build the dashboard (`npm ci`, `npm run check`
   with Node 22).
7. Build the Phase 1 package.
8. Upload the package as a workflow artifact.

## Continuous delivery

The [CD workflow](../.github/workflows/cd.yml) runs for `v*` tags or manual dispatch of an existing tag:

1. Checkout the exact release tag.
2. Re-run the complete quality gate.
3. Build the package deterministically.
4. Upload the package artifact.
5. Publish or verify the GitHub release.

## Optional future deployment

No application deployment is configured. If a target is selected later, design its deployment
and secret handling for that target rather than assuming Azure or another cloud:

- Build and publish container images by immutable digest.
- Deploy PostgreSQL migrations first.
- Deploy backend services.
- Run smoke and security checks.
- Deploy the dashboard only after backend health checks pass.
- Promote the approved runtime between environments.

The current workflows do not store deployment credentials. If a future target is cloud-hosted,
prefer short-lived identity federation over long-lived credentials.
