"""HTTP surface of the orchestrator."""

import os
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException
from opentelemetry import trace
from pydantic import BaseModel, Field

from storeops import __version__
from storeops.agent import Caller, StoreOpsAgent
from storeops.auth import AuthError, KeyResolver, authenticate, dev_caller
from storeops.config import Settings

# Set by the platform on every Azure compute option this repository deploys to.
_AZURE_MARKERS = ("CONTAINER_APP_NAME", "WEBSITE_SITE_NAME", "KUBERNETES_SERVICE_HOST")


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class Citation(BaseModel):
    doc_id: str
    title: str
    section: str
    version: str


class ChatResponse(BaseModel):
    answer: str
    citations: list[Citation]
    tool_calls: list[str]
    usage: dict[str, int]
    trace_id: str


def create_app(
    settings: Settings,
    agent_factory: Callable[[], StoreOpsAgent],
    resolve_key: KeyResolver | None = None,
) -> FastAPI:
    if settings.auth_mode == "dev" and any(os.environ.get(m) for m in _AZURE_MARKERS):
        raise RuntimeError("auth_mode=dev is refused when running on Azure compute")
    if settings.auth_mode == "entra" and not (settings.tenant_id and settings.api_audience and resolve_key):
        raise RuntimeError("auth_mode=entra needs tenant_id, api_audience and a signing-key resolver")

    app = FastAPI(title="StoreOps orchestrator", version=__version__, docs_url=None, redoc_url=None)
    state: dict[str, StoreOpsAgent] = {}

    def get_agent() -> StoreOpsAgent:
        if "agent" not in state:
            state["agent"] = agent_factory()
        return state["agent"]

    def get_caller(
        authorization: Annotated[str | None, Header()] = None,
        x_dev_groups: Annotated[str | None, Header()] = None,
        x_dev_store: Annotated[str | None, Header()] = None,
    ) -> Caller:
        try:
            if settings.auth_mode == "dev":
                return dev_caller(x_dev_groups, x_dev_store, settings)
            assert resolve_key is not None
            return authenticate(authorization, settings, resolve_key)
        except AuthError as exc:
            headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
            raise HTTPException(exc.status, exc.detail, headers=headers) from exc

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        """Liveness: the process is up. Touches no dependency."""
        return {"status": "ok", "version": __version__}

    @app.get("/readyz", include_in_schema=False)
    def readyz() -> dict[str, str]:
        """Readiness: clients for the model, search and data store have been constructed."""
        get_agent()
        return {"status": "ready"}

    @app.post("/v1/chat", response_model=ChatResponse)
    def chat(
        request: ChatRequest,
        caller: Annotated[Caller, Depends(get_caller)],
        agent: Annotated[StoreOpsAgent, Depends(get_agent)],
    ) -> ChatResponse:
        result = agent.ask(request.message, caller)
        span_context = trace.get_current_span().get_span_context()
        trace_id = f"{span_context.trace_id:032x}" if span_context.is_valid else ""
        return ChatResponse(
            answer=result.answer,
            citations=[Citation(**c) for c in result.citations],
            tool_calls=result.tool_calls,
            usage=result.usage,
            trace_id=trace_id,
        )

    return app
