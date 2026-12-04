#!/usr/bin/env bash
# Provision (or update) the evaluation environment in one resource group.
#
#   CHAT_MODEL=<name> CHAT_MODEL_VERSION=<version> scripts/deploy.sh
#
# Optional: RESOURCE_GROUP (rg-storeops-eval), LOCATION (eastus2), SEARCH_SKU (free|basic),
#           DEPLOY_APIM (false|true), APIM_PUBLISHER_EMAIL, ORCHESTRATOR_IMAGE, API_AUDIENCE, GROUP_IDS_JSON.
#
# Requires: Azure CLI, signed in (`az login`) to the subscription you intend to use.
set -euo pipefail

RESOURCE_GROUP="${RESOURCE_GROUP:-rg-storeops-eval}"
LOCATION="${LOCATION:-eastus2}"
: "${CHAT_MODEL:?Set CHAT_MODEL to a chat model your subscription has quota for}"
: "${CHAT_MODEL_VERSION:?Set CHAT_MODEL_VERSION to the version of that model}"
GROUP_IDS_JSON="${GROUP_IDS_JSON:-}"
[[ -n "${GROUP_IDS_JSON}" ]] || GROUP_IDS_JSON='{}'

cd "$(dirname "$0")/.."

subscription="$(az account show --query name -o tsv)"
deployer="$(az ad signed-in-user show --query id -o tsv)"
echo "Subscription : ${subscription}"
echo "Resource group: ${RESOURCE_GROUP} (${LOCATION})"
echo "API Management: ${DEPLOY_APIM:-false}  |  AI Search tier: ${SEARCH_SKU:-free}"
read -r -p "Create or update these resources? [y/N] " answer
[[ "${answer}" == "y" || "${answer}" == "Y" ]] || { echo "Cancelled."; exit 1; }

az group create --name "${RESOURCE_GROUP}" --location "${LOCATION}" --tags workload=storeops environment=evaluation --output none

az deployment group create \
  --resource-group "${RESOURCE_GROUP}" \
  --name "storeops-$(date +%Y%m%d%H%M%S)" \
  --template-file infra/main.bicep \
  --parameters \
      deployerPrincipalId="${deployer}" \
      chatModelName="${CHAT_MODEL}" \
      chatModelVersion="${CHAT_MODEL_VERSION}" \
      searchSku="${SEARCH_SKU:-free}" \
      deployApim="${DEPLOY_APIM:-false}" \
      apimPublisherEmail="${APIM_PUBLISHER_EMAIL:-}" \
      orchestratorImage="${ORCHESTRATOR_IMAGE:-mcr.microsoft.com/k8se/quickstart:latest}" \
      apiAudience="${API_AUDIENCE:-}" \
      groupIdsJson="${GROUP_IDS_JSON}" \
  --query properties.outputs \
  --output json | tee .azure-outputs.json

echo "Outputs saved to .azure-outputs.json"
