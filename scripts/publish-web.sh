#!/usr/bin/env bash
# Publish the static web app to App Service and point it at the API gateway.
#
#   scripts/publish-web.sh
#
# Reads the site name, gateway URL and web origin from .azure-outputs.json, and the app registration IDs
# from .apps.json. Also registers the hosted address as an allowed sign-in redirect for the web app.
set -euo pipefail
cd "$(dirname "$0")/.."
RESOURCE_GROUP="${RESOURCE_GROUP:-rg-storeops-eval}"

read_output() { python3 -c "import json,sys; d={k.upper():v['value'] for k,v in json.load(open('.azure-outputs.json')).items()}; print(d[sys.argv[1]])" "$1"; }
read_app() { python3 -c "import json,sys; print(json.load(open('.apps.json'))[sys.argv[1]])" "$1"; }

site="$(read_output WEB_SITE_NAME)"
origin="$(read_output WEB_ORIGIN)"
gateway="$(read_output APIM_GATEWAY_URL)"
web_client="$(read_app web)"
api_client="$(read_app api)"
tenant="$(az account show --query tenantId -o tsv)"

staging="$(mktemp -d)"
trap 'rm -rf "${staging}"' EXIT
cp -R web/index.html web/app.js web/styles.css web/vendor "${staging}/"
cat > "${staging}/config.js" <<CONFIG
window.STOREOPS_CONFIG = {
  tenantId: "${tenant}",
  clientId: "${web_client}",
  apiScope: "api://${api_client}/Assistant.Ask",
  apiBase: "${gateway}/assistant",
};
CONFIG
(cd "${staging}" && zip -qr site.zip index.html app.js styles.css config.js vendor)

object_id="$(az ad app show --id "${web_client}" --query id -o tsv)"
az rest --method patch --url "https://graph.microsoft.com/v1.0/applications/${object_id}" \
  --body "{\"spa\":{\"redirectUris\":[\"http://localhost:5173/\",\"${origin}/\"]}}" --output none

az webapp deploy --resource-group "${RESOURCE_GROUP}" --name "${site}" --src-path "${staging}/site.zip" --type zip --output none
echo "Published ${origin}"
