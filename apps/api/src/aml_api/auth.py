"""NFR-06/NFR-07: verify Keycloak access tokens and read the person's realm roles.

A token is accepted only if it is RS256-signed by the realm, unexpired, from the expected
issuer, issued to the dashboard client (``azp``), and names a subject. Unknown roles are
ignored, so a person with no SRS role is denied by default.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import jwt

SRS_ROLES = frozenset(
    {
        "l1_investigator",
        "l2_senior_investigator",
        "mlro",
        "governance_officer",
        "platform_admin",
        "auditor",
    }
)


class AuthError(PermissionError):
    """The request is not authenticated."""


@dataclass(frozen=True)
class Principal:
    user_id: str
    roles: frozenset[str]


class KeycloakTokenVerifier:
    def __init__(
        self,
        *,
        issuer: str,
        client_id: str,
        signing_key: Callable[[str], Any],
        leeway_seconds: int = 0,
    ):
        """``signing_key`` returns the public key for a token, e.g. from the realm's JWKS."""
        if not issuer or not client_id:
            raise ValueError("An issuer and a client ID are required")
        self._issuer = issuer
        self._client_id = client_id
        self._signing_key = signing_key
        self._leeway = leeway_seconds

    @classmethod
    def from_jwks(cls, *, issuer: str, client_id: str, jwks_uri: str) -> "KeycloakTokenVerifier":
        client = jwt.PyJWKClient(jwks_uri)
        return cls(
            issuer=issuer,
            client_id=client_id,
            signing_key=lambda token: client.get_signing_key_from_jwt(token).key,
        )

    def verify(self, token: str) -> Principal:
        try:
            claims = jwt.decode(
                token,
                self._signing_key(token),
                algorithms=["RS256"],
                issuer=self._issuer,
                leeway=self._leeway,
                options={"require": ["exp", "iat", "iss", "sub"], "verify_aud": False},
            )
        except jwt.PyJWTError as error:
            raise AuthError("Invalid or expired access token") from error
        if claims.get("azp") != self._client_id:
            raise AuthError("Access token was not issued to this client")
        roles = (claims.get("realm_access") or {}).get("roles") or []
        if not isinstance(roles, list):
            raise AuthError("Access token roles are malformed")
        return Principal(user_id=str(claims["sub"]), roles=frozenset(roles) & SRS_ROLES)
