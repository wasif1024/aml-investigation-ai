"""Run the API locally for the dashboard: ``uv run python -m aml_api --demo``.

Tokens are verified against the local Keycloak realm's signing keys (JWKS), so the API
accepts only tokens Keycloak issued to the ``aml-dashboard`` client. There is no
development bypass.
"""

import argparse
import os
from datetime import UTC, datetime
from pathlib import Path

import uvicorn
from aml_case import SQLiteCaseStore

from .app import create_app
from .auth import KeycloakTokenVerifier
from .demo import load_demo_cases

DEFAULT_ISSUER = "http://localhost:8180/realms/aml-local"
DASHBOARD_CLIENT = "aml-dashboard"


def _as_of(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m aml_api", description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--database", type=Path, default=Path(".local/cases.sqlite"))
    parser.add_argument(
        "--demo", action="store_true", help="Load the seeded demo cases into an empty store"
    )
    parser.add_argument(
        "--as-of",
        type=_as_of,
        help="Fix the clock for case ages (ISO date), so demo ages stay reproducible",
    )
    parser.add_argument(
        "--issuer", default=os.environ.get("AML_OIDC_ISSUER", DEFAULT_ISSUER).rstrip("/")
    )
    args = parser.parse_args(argv)

    args.database.parent.mkdir(parents=True, exist_ok=True)
    store = SQLiteCaseStore(args.database)
    if args.demo and store.queue().total == 0:
        print(f"Loaded {load_demo_cases(store)} demo cases into {args.database}")
    verifier = KeycloakTokenVerifier.from_jwks(
        issuer=args.issuer,
        client_id=DASHBOARD_CLIENT,
        jwks_uri=f"{args.issuer}/protocol/openid-connect/certs",
    )
    clock = (lambda: args.as_of) if args.as_of else (lambda: datetime.now(UTC))
    app = create_app(cases=store, verifier=verifier, clock=clock)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
