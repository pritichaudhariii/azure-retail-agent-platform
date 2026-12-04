// Azure retail agent platform - resource-group-scoped deployment.
//
// Principles applied throughout:
//   * No keys. Local (key) authentication is disabled on Foundry, AI Search and Cosmos DB; every caller
//     is a Microsoft Entra identity with a narrowly scoped data-plane role.
//   * One user-assigned managed identity for the workload, so the same identity (and the same role
//     assignments) can be attached to Container Apps, AKS and App Service.
//   * Everything sized for a short-lived evaluation environment. SKUs are parameters; the defaults are the
//     cheapest tiers that still support the features this repository demonstrates.

targetScope = 'resourceGroup'

@description('Azure region for all resources.')
param location string = resourceGroup().location

@description('Short lowercase prefix used in resource names (3-8 characters).')
@minLength(3)
@maxLength(8)
param prefix string = 'lmops'

@description('Object ID of the person or pipeline identity that ingests data (data-plane writer roles).')
param deployerPrincipalId string

@description('Principal type of the deployer: User for a person, ServicePrincipal for a pipeline.')
@allowed(['User', 'ServicePrincipal'])
param deployerPrincipalType string = 'User'

@description('Azure AI Search tier. free = no cost; basic if the free tier cannot run semantic queries.')
@allowed(['free', 'basic'])
param searchSku string = 'free'

@description('Chat model to deploy in Foundry. Chosen at deploy time from what the subscription has quota for.')
param chatModelName string
param chatModelVersion string
@description('Thousands of tokens per minute for the chat deployment.')
param chatCapacity int = 20

param embeddingModelName string = 'text-embedding-3-small'
param embeddingModelVersion string = '1'
param embeddingCapacity int = 20
param embeddingDimensions int = 1536

@description('Deployment SKU for models, e.g. GlobalStandard or Standard.')
param modelSkuName string = 'GlobalStandard'

@description('Container image for the orchestrator. Defaults to a public placeholder for the first deployment, before an image has been pushed.')
param orchestratorImage string = 'mcr.microsoft.com/k8se/quickstart:latest'

@description('App ID URI or client ID of the API app registration (token audience). Empty until scripts/entra-setup.sh has run.')
param apiAudience string = ''

@description('Map of audience key to Entra group object ID, as JSON. Empty until scripts/entra-setup.sh has run.')
param groupIdsJson string = '{}'

@description('Comma-separated browser origins allowed to call the orchestrator directly (the web front end).')
param corsOrigins string = ''

@description('Deploy Azure Container Registry (Basic). Off by default: public images can be pulled from GitHub Container Registry at no cost.')
param deployRegistry bool = false

@description('Subject claim of the GitHub Actions identity allowed to release (see modules/github-identity.bicep). Empty = no release identity.')
param githubSubject string = ''

@description('Deploy API Management.')
param deployApim bool = false

@description('API Management tier. Consumption has no standing cost; Developer adds per-user rate limits and the model gateway.')
@allowed(['Consumption', 'Developer'])
param apimSku string = 'Consumption'

@description('Deploy the web front end to App Service (Free tier).')
param deployWeb bool = false

@description('Publisher e-mail shown in API Management. Required when deployApim is true.')
param apimPublisherEmail string = ''

var suffix = uniqueString(resourceGroup().id)
var names = {
  logs: '${prefix}-logs-${suffix}'
  insights: '${prefix}-appi-${suffix}'
  identity: '${prefix}-id-orchestrator'
  registry: toLower('${prefix}acr${suffix}')
  search: '${prefix}-search-${suffix}'
  cosmos: '${prefix}-cosmos-${suffix}'
  foundry: '${prefix}-foundry-${suffix}'
  project: 'storeops'
  environment: '${prefix}-cae-${suffix}'
  orchestrator: '${prefix}-orchestrator'
  apim: '${prefix}-apim-${suffix}'
  webPlan: '${prefix}-plan-web'
  githubIdentity: '${prefix}-id-github'
  web: '${prefix}-web-${suffix}'
}
var tags = {
  workload: 'storeops'
  environment: 'evaluation'
}

module core 'modules/core.bicep' = {
  name: 'core'
  params: {
    location: location
    tags: tags
    logAnalyticsName: names.logs
    appInsightsName: names.insights
    identityName: names.identity
    registryName: names.registry
    deployRegistry: deployRegistry
  }
}

module data 'modules/data.bicep' = {
  name: 'data'
  params: {
    location: location
    tags: tags
    searchName: names.search
    searchSku: searchSku
    cosmosName: names.cosmos
    workloadPrincipalId: core.outputs.identityPrincipalId
    deployerPrincipalId: deployerPrincipalId
    deployerPrincipalType: deployerPrincipalType
  }
}

module foundry 'modules/foundry.bicep' = {
  name: 'foundry'
  params: {
    location: location
    tags: tags
    accountName: names.foundry
    projectName: names.project
    chatModelName: chatModelName
    chatModelVersion: chatModelVersion
    chatCapacity: chatCapacity
    embeddingModelName: embeddingModelName
    embeddingModelVersion: embeddingModelVersion
    embeddingCapacity: embeddingCapacity
    modelSkuName: modelSkuName
    workloadPrincipalId: core.outputs.identityPrincipalId
    deployerPrincipalId: deployerPrincipalId
    deployerPrincipalType: deployerPrincipalType
  }
}

module foundryConnections 'modules/foundry-connections.bicep' = {
  name: 'foundry-connections'
  params: {
    foundryAccountName: names.foundry
    projectName: names.project
    appInsightsName: names.insights
    searchName: names.search
  }
  dependsOn: [core, data, foundry]
}

module web 'modules/web.bicep' = if (deployWeb) {
  name: 'web'
  params: {
    location: location
    tags: tags
    planName: names.webPlan
    siteName: names.web
  }
}

module apim 'modules/apim.bicep' = if (deployApim) {
  name: 'apim'
  params: {
    location: location
    tags: tags
    apimName: names.apim
    publisherEmail: apimPublisherEmail
    appInsightsId: core.outputs.appInsightsId
    appInsightsConnectionString: core.outputs.appInsightsConnectionString
    foundryEndpoint: foundry.outputs.endpoint
    orchestratorFqdn: apps.outputs.orchestratorFqdn
    workloadClientId: core.outputs.identityClientId
    apiAudience: apiAudience
    sku: apimSku
    webOrigin: deployWeb ? web!.outputs.origin : ''
  }
}

module apps 'modules/apps.bicep' = {
  name: 'apps'
  params: {
    location: location
    tags: tags
    environmentName: names.environment
    appName: names.orchestrator
    image: orchestratorImage
    logAnalyticsName: names.logs
    identityId: core.outputs.identityId
    identityClientId: core.outputs.identityClientId
    registryLoginServer: core.outputs.registryLoginServer
    appInsightsConnectionString: core.outputs.appInsightsConnectionString
    // The orchestrator talks to models directly until the gateway exists; scripts/deploy.sh switches
    // STOREOPS_OPENAI_ENDPOINT to the API Management URL once it is deployed.
    openAiEndpoint: foundry.outputs.endpoint
    searchEndpoint: data.outputs.searchEndpoint
    cosmosEndpoint: data.outputs.cosmosEndpoint
    embeddingModelName: embeddingModelName
    embeddingDimensions: embeddingDimensions
    apiAudience: apiAudience
    groupIdsJson: groupIdsJson
    corsOrigins: corsOrigins
  }
}

module githubIdentity 'modules/github-identity.bicep' = if (!empty(githubSubject)) {
  name: 'github-identity'
  params: {
    location: location
    tags: tags
    identityName: names.githubIdentity
    subject: githubSubject
    foundryAccountName: names.foundry
    searchName: names.search
    cosmosName: names.cosmos
    containerAppName: names.orchestrator
    workloadIdentityName: names.identity
  }
  dependsOn: [core, data, foundry, apps]
}

output GITHUB_RELEASE_CLIENT_ID string = !empty(githubSubject) ? githubIdentity!.outputs.clientId : ''
output AZURE_LOCATION string = location
output REGISTRY_LOGIN_SERVER string = core.outputs.registryLoginServer
output REGISTRY_NAME string = deployRegistry ? names.registry : ''
output WORKLOAD_IDENTITY_CLIENT_ID string = core.outputs.identityClientId
output ORCHESTRATOR_APP_NAME string = names.orchestrator
output ORCHESTRATOR_URL string = 'https://${apps.outputs.orchestratorFqdn}'
output STOREOPS_OPENAI_ENDPOINT string = foundry.outputs.endpoint
output STOREOPS_SEARCH_ENDPOINT string = data.outputs.searchEndpoint
output STOREOPS_COSMOS_ENDPOINT string = data.outputs.cosmosEndpoint
output FOUNDRY_PROJECT_ENDPOINT string = foundry.outputs.projectEndpoint
output APPLICATIONINSIGHTS_NAME string = names.insights
output WEB_SITE_NAME string = deployWeb ? web!.outputs.siteName : ''
output WEB_ORIGIN string = deployWeb ? web!.outputs.origin : ''
output APIM_GATEWAY_URL string = deployApim ? apim!.outputs.gatewayUrl : ''
