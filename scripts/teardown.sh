#!/usr/bin/env bash
# Delete everything this repository created, then purge the soft-deleted resources that would otherwise
# hold their names (and, for API Management, block re-creation) for days.
#
#   scripts/teardown.sh            # asks for confirmation
set -euo pipefail

RESOURCE_GROUP="${RESOURCE_GROUP:-rg-storeops-eval}"

if ! az group show --name "${RESOURCE_GROUP}" --output none 2>/dev/null; then
  echo "Resource group ${RESOURCE_GROUP} does not exist. Nothing to delete."
  exit 0
fi

echo "This deletes resource group ${RESOURCE_GROUP} and everything in it:"
az resource list --resource-group "${RESOURCE_GROUP}" --query "[].{type:type, name:name}" --output table
read -r -p "Type the resource group name to confirm: " answer
[[ "${answer}" == "${RESOURCE_GROUP}" ]] || { echo "Cancelled."; exit 1; }

foundry_accounts="$(az cognitiveservices account list --resource-group "${RESOURCE_GROUP}" --query "[].{n:name,l:location}" -o tsv)"
apim_services="$(az apim list --resource-group "${RESOURCE_GROUP}" --query "[].{n:name,l:location}" -o tsv)"

az group delete --name "${RESOURCE_GROUP}" --yes
echo "Resource group deleted."

while read -r name location; do
  [[ -n "${name}" ]] || continue
  az cognitiveservices account purge --name "${name}" --resource-group "${RESOURCE_GROUP}" --location "${location}" || true
done <<< "${foundry_accounts}"

while read -r name location; do
  [[ -n "${name}" ]] || continue
  az apim deletedservice purge --service-name "${name}" --location "${location}" || true
done <<< "${apim_services}"

echo "Done. Entra app registrations and groups are directory objects, not resources; they cost nothing"
echo "and are not removed by this script."
