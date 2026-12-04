#!/usr/bin/env bash
# Run the orchestrator locally against the deployed Azure services, with real Entra token validation.
# Reads endpoints from .env; authenticates to Azure with your `az login` session.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:$PATH"
export STOREOPS_AUTH_MODE=entra
export STOREOPS_API_AUDIENCE="${STOREOPS_API_AUDIENCE:-$(python3 -c "import json;print(json.load(open('.apps.json'))['api'])")}"
export STOREOPS_CORS_ORIGINS="${STOREOPS_CORS_ORIGINS:-http://localhost:5173}"
if [[ -z "${STOREOPS_APPLICATIONINSIGHTS_CONNECTION_STRING:-}" && -n "${APPINSIGHTS_NAME:-}" ]]; then
  # `az resource show` needs no CLI extension (the app-insights commands prompt to install one).
  STOREOPS_APPLICATIONINSIGHTS_CONNECTION_STRING="$(az resource show \
    --name "${APPINSIGHTS_NAME}" --resource-group "${RESOURCE_GROUP:-rg-storeops-eval}" \
    --resource-type Microsoft.Insights/components \
    --query properties.ConnectionString -o tsv 2>/dev/null </dev/null || true)"
  export STOREOPS_APPLICATIONINSIGHTS_CONNECTION_STRING
fi
exec uv run uvicorn storeops.main:app --host 127.0.0.1 --port "${PORT:-8000}"
