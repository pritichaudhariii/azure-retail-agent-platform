// Azure Container Apps: environment and the orchestrator app.
// Scale to zero when idle; revisions in "multiple" mode so a new image can be evaluated before it takes
// traffic (see the release workflow).

param location string
param tags object
param environmentName string
param appName string
param image string
param logAnalyticsName string
param identityId string
param identityClientId string
param registryLoginServer string
@secure()
param appInsightsConnectionString string
param openAiEndpoint string
param searchEndpoint string
param cosmosEndpoint string
param embeddingModelName string
param embeddingDimensions int
param apiAudience string
param groupIdsJson string
param corsOrigins string

// The placeholder image used before the first push listens on 80; the orchestrator listens on 8000.
var isPlaceholder = startsWith(image, 'mcr.microsoft.com/')
var targetPort = isPlaceholder ? 80 : 8000

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: logAnalyticsName
}

resource environment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: environmentName
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
    workloadProfiles: [
      { name: 'Consumption', workloadProfileType: 'Consumption' }
    ]
  }
}

resource orchestrator 'Microsoft.App/containerApps@2024-03-01' = {
  name: appName
  location: location
  tags: union(tags, { 'azd-service-name': 'orchestrator' })
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identityId}': {} }
  }
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Multiple'
      ingress: {
        external: true
        targetPort: targetPort
        transport: 'auto'
        allowInsecure: false
      }
      registries: (isPlaceholder || empty(registryLoginServer) || !startsWith(image, registryLoginServer)) ? [] : [
        { server: registryLoginServer, identity: identityId }
      ]
      secrets: [
        { name: 'appinsights-connection-string', value: appInsightsConnectionString }
      ]
    }
    template: {
      containers: [
        {
          name: 'orchestrator'
          image: image
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            // Tells DefaultAzureCredential which user-assigned identity to use.
            { name: 'AZURE_CLIENT_ID', value: identityClientId }
            { name: 'STOREOPS_AUTH_MODE', value: 'entra' }
            { name: 'STOREOPS_TENANT_ID', value: tenant().tenantId }
            { name: 'STOREOPS_API_AUDIENCE', value: apiAudience }
            { name: 'STOREOPS_GROUP_IDS', value: groupIdsJson }
            { name: 'STOREOPS_CORS_ORIGINS', value: corsOrigins }
            { name: 'STOREOPS_OPENAI_ENDPOINT', value: openAiEndpoint }
            { name: 'STOREOPS_SEARCH_ENDPOINT', value: searchEndpoint }
            { name: 'STOREOPS_COSMOS_ENDPOINT', value: cosmosEndpoint }
            { name: 'STOREOPS_EMBEDDING_MODEL', value: embeddingModelName }
            { name: 'STOREOPS_EMBEDDING_DIMENSIONS', value: string(embeddingDimensions) }
            {
              name: 'STOREOPS_APPLICATIONINSIGHTS_CONNECTION_STRING'
              secretRef: 'appinsights-connection-string'
            }
          ]
          probes: isPlaceholder ? [] : [
            {
              type: 'Liveness'
              httpGet: { path: '/healthz', port: 8000 }
              periodSeconds: 20
            }
            {
              type: 'Readiness'
              httpGet: { path: '/readyz', port: 8000 }
              initialDelaySeconds: 5
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: {
        minReplicas: 0
        maxReplicas: 3
        rules: [
          { name: 'http', http: { metadata: { concurrentRequests: '20' } } }
        ]
      }
    }
  }
}

output orchestratorFqdn string = orchestrator.properties.configuration.ingress.fqdn
output environmentId string = environment.id
