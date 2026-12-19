import os
from typing import Any

from fastmcp import Context, FastMCP
from fastmcp.server.auth import JWTVerifier
from fastmcp.server.dependencies import get_access_token

from .gateway import AgentIdentity, InvestigationDraft, ToolGateway

_REQUIRED_SCOPE = "aml:investigate"


def jwt_verifier_from_environment() -> JWTVerifier:
    jwks_uri = os.environ.get("MCP_JWKS_URI")
    issuer = os.environ.get("MCP_TOKEN_ISSUER")
    audience = os.environ.get("MCP_TOKEN_AUDIENCE")
    if not jwks_uri or not issuer or not audience:
        raise RuntimeError("MCP JWKS URI, token issuer, and audience must be configured")
    return JWTVerifier(
        jwks_uri=jwks_uri,
        issuer=issuer,
        audience=audience,
        required_scopes=[_REQUIRED_SCOPE],
        ssrf_safe=True,
    )


def _identity_from_context() -> AgentIdentity:
    token = get_access_token()
    if token is None:
        raise PermissionError("Authenticated agent identity is required")
    claims = token.claims
    if claims.get("service") != "aml-agent-runtime":
        raise PermissionError("MCP token is not issued to the agent runtime")
    try:
        identity = AgentIdentity(
            agent_name=str(claims["agent_name"]),
            run_id=str(claims["run_id"]),
            case_id=str(claims["case_id"]),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise PermissionError("MCP token is missing required run claims") from error
    if not all((identity.agent_name, identity.run_id, identity.case_id)):
        raise PermissionError("MCP token contains empty run claims")
    return identity


def create_mcp_server(gateway: ToolGateway, auth: JWTVerifier) -> FastMCP:
    server = FastMCP(
        name="AML Investigation Gateway",
        instructions="Case-scoped AML tools. Caller identity and case scope come from the verified token.",
        auth=auth,
        mask_error_details=True,
        strict_input_validation=True,
    )

    @server.tool
    async def get_case(case_id: str, ctx: Context) -> dict[str, Any]:
        """Return the case in the current authenticated run."""
        return await gateway.invoke(_identity_from_context(), "get_case", {"case_id": case_id})

    @server.tool
    async def get_transactions(
        customer_id: str,
        start_date: str,
        end_date: str,
        ctx: Context,
        page: int = 1,
    ) -> dict[str, Any]:
        """Return up to 200 case-linked transactions in the requested date window."""
        return await gateway.invoke(
            _identity_from_context(),
            "get_transactions",
            {
                "customer_id": customer_id,
                "start_date": start_date,
                "end_date": end_date,
                "page": page,
            },
        )

    @server.tool
    async def explain_rule_hit(alert_id: str, ctx: Context) -> dict[str, Any]:
        """Return rule metadata and case-linked evidence for an alert in the current case."""
        return await gateway.invoke(
            _identity_from_context(), "explain_rule_hit", {"alert_id": alert_id}
        )

    @server.tool
    async def get_customer_profile(customer_id: str, ctx: Context) -> dict[str, Any]:
        """Return an activity summary from transactions linked to current case alerts."""
        return await gateway.invoke(
            _identity_from_context(), "get_customer_profile", {"customer_id": customer_id}
        )

    @server.tool
    async def get_counterparty_graph(
        customer_id: str, ctx: Context, depth: int = 1
    ) -> dict[str, Any]:
        """Return direct case-scoped counterparties and the depth available from evidence."""
        return await gateway.invoke(
            _identity_from_context(),
            "get_counterparty_graph",
            {"customer_id": customer_id, "depth": depth},
        )

    @server.tool
    async def search_prior_cases(customer_id: str, ctx: Context) -> dict[str, Any]:
        """Return synthetic closed-case metadata for the current case's customer."""
        return await gateway.invoke(
            _identity_from_context(), "search_prior_cases", {"customer_id": customer_id}
        )

    @server.tool
    async def submit_draft(case_id: str, draft: InvestigationDraft, ctx: Context) -> dict[str, Any]:
        """Validate and submit the cited draft for human review; no other writes are allowed."""
        return await gateway.invoke(
            _identity_from_context(),
            "submit_draft",
            {"case_id": case_id, "draft": draft.model_dump(mode="json")},
        )

    return server
