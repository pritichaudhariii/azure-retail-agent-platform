"""OpenTelemetry setup.

With a connection string, traces, metrics and logs go to Application Insights through the Azure Monitor
distro, which also instruments FastAPI and outbound HTTP so one trace covers request -> agent -> search /
Cosmos DB / model. Without one (tests, offline runs) the OpenTelemetry API stays a no-op.
"""

from __future__ import annotations

import logging

from storeops.config import Settings

_configured = False


def configure_telemetry(settings: Settings) -> bool:
    global _configured
    if _configured or not settings.applicationinsights_connection_string:
        return _configured
    from azure.monitor.opentelemetry import configure_azure_monitor
    from opentelemetry.sdk.resources import Resource

    configure_azure_monitor(
        connection_string=settings.applicationinsights_connection_string,
        resource=Resource.create({"service.name": settings.agent_name, "service.namespace": "storeops"}),
        logger_name="storeops",
    )
    logging.getLogger("storeops").setLevel(logging.INFO)
    _configured = True
    return True
