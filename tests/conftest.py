"""Test-suite guards."""

import pytest
from langsmith import Client


@pytest.fixture(autouse=True)
def no_langsmith_network(monkeypatch):
    """Fail any test whose traces would reach a real LangSmith endpoint.

    Leakage tests use a recording ``Client`` subclass that overrides the send; any other
    client that tries to send is recorded here and fails the test.
    """
    attempts: list[str] = []

    def refuse(self, method, pathname, **_):
        attempts.append(f"{method} {pathname}")
        raise RuntimeError("Tests must not contact LangSmith")

    monkeypatch.setattr(Client, "request_with_retries", refuse)
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    monkeypatch.delenv("LANGCHAIN_TRACING_V2", raising=False)
    yield
    from langchain_core.tracers.langchain import wait_for_all_tracers

    wait_for_all_tracers()
    assert attempts == [], f"A test tried to send traces to LangSmith: {attempts}"
