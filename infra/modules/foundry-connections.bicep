// Wires the Foundry project to the services its agents use:
//   * Application Insights - where prompt, hosted and linked external agents send traces
//   * Azure AI Search      - used by the prompt agent's search tool, keyless (Microsoft Entra)
// and gives the Foundry identities the search roles that tool needs.

param foundryAccountName string
param projectName string
param appInsightsName string
param searchName string

var searchIndexDataReader = '1407120a-92aa-4202-b7e9-c0e197c71c8f'
// The search tool reads the index definition before it queries, which needs a control-plane role.
var searchServiceContributor = '7ca78c08-252a-4471-8644-bb5ff32d4ba0'

resource account 'Microsoft.CognitiveServices/accounts@2025-04-01-preview' existing = {
  name: foundryAccountName
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-04-01-preview' existing = {
  parent: account
  name: projectName
}

resource insights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: appInsightsName
}

resource search 'Microsoft.Search/searchServices@2023-11-01' existing = {
  name: searchName
}

resource insightsConnection 'Microsoft.CognitiveServices/accounts/projects/connections@2025-04-01-preview' = {
  parent: project
  name: 'appinsights'
  properties: {
    category: 'AppInsights'
    target: insights.id
    authType: 'ApiKey'
    isSharedToAll: true
    // An ingestion connection string, not an account key: it permits writing telemetry only.
    credentials: { key: insights.properties.ConnectionString }
    metadata: { ApiType: 'Azure', ResourceId: insights.id }
  }
}

resource searchConnection 'Microsoft.CognitiveServices/accounts/projects/connections@2025-04-01-preview' = {
  parent: project
  name: 'policies-search'
  properties: {
    category: 'CognitiveSearch'
    target: 'https://${search.name}.search.windows.net'
    authType: 'AAD'
    isSharedToAll: true
    metadata: { ApiType: 'Azure', ResourceId: search.id }
  }
}

// Role assignment names must be known before deployment starts, so they are derived from fixed labels
// rather than from the identities' principal IDs.
var grants = [
  { label: 'foundry-account', role: searchIndexDataReader }
  { label: 'foundry-account', role: searchServiceContributor }
  { label: 'foundry-project', role: searchIndexDataReader }
  { label: 'foundry-project', role: searchServiceContributor }
]

resource searchRoles 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for grant in grants: {
    scope: search
    name: guid(search.id, grant.label, grant.role)
    properties: {
      principalId: grant.label == 'foundry-account' ? account.identity.principalId : project.identity.principalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', grant.role)
    }
  }
]
