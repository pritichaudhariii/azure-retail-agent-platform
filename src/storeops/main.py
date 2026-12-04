"""ASGI entry point: ``uvicorn storeops.main:app``."""

from __future__ import annotations

from storeops.api import create_app
from storeops.auth import jwks_key_resolver
from storeops.azure_clients import build_agent
from storeops.config import get_settings
from storeops.telemetry import configure_telemetry

settings = get_settings()
configure_telemetry(settings)
app = create_app(
    settings,
    agent_factory=lambda: build_agent(settings),
    resolve_key=jwks_key_resolver(settings.tenant_id) if settings.auth_mode == "entra" else None,
)
