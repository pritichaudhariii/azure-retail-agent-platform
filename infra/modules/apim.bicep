// API Management as the single entry point:
//   /assistant  -> the orchestrator (user tokens; per-user rate limit on tiers that support it)
//   /models     -> Foundry model deployments (workload tokens, token budget, token metrics)
//
// Two tiers are supported, and the difference is the point:
//   Consumption - no standing cost, first million calls a month free. Supports token validation and CORS.
//                 Does not support rate-limit-by-key or llm-token-limit, so /models is not deployed on it.
//   Developer   - everything in this file, with no SLA: right for evaluation, wrong for production.

param location string
param tags object
param apimName string
param publisherEmail string
param appInsightsId string
@secure()
param appInsightsConnectionString string
param foundryEndpoint string
param orchestratorFqdn string
param workloadClientId string
param apiAudience string
@allowed(['Consumption', 'Developer'])
param sku string
@description('Browser origin of the web front end, allowed by the CORS policy.')
param webOrigin string

var isConsumption = sku == 'Consumption'

resource apim 'Microsoft.ApiManagement/service@2023-09-01-preview' = {
  name: apimName
  location: location
  tags: tags
  sku: { name: sku, capacity: isConsumption ? 0 : 1 }
  identity: { type: 'SystemAssigned' }
  properties: {
    publisherEmail: publisherEmail
    publisherName: 'Larkfield Markets Platform Team'
  }
}

resource tenantIdValue 'Microsoft.ApiManagement/service/namedValues@2023-09-01-preview' = {
  parent: apim
  name: 'tenant-id'
  properties: { displayName: 'tenant-id', value: tenant().tenantId }
}

resource apiAudienceValue 'Microsoft.ApiManagement/service/namedValues@2023-09-01-preview' = {
  parent: apim
  name: 'api-audience'
  properties: { displayName: 'api-audience', value: empty(apiAudience) ? 'not-configured' : apiAudience }
}

resource webOriginValue 'Microsoft.ApiManagement/service/namedValues@2023-09-01-preview' = {
  parent: apim
  name: 'web-origin'
  properties: { displayName: 'web-origin', value: empty(webOrigin) ? 'https://not-configured.invalid' : webOrigin }
}

resource workloadClientIdValue 'Microsoft.ApiManagement/service/namedValues@2023-09-01-preview' = {
  parent: apim
  name: 'workload-client-id'
  properties: { displayName: 'workload-client-id', value: workloadClientId }
}

resource logger 'Microsoft.ApiManagement/service/loggers@2023-09-01-preview' = {
  parent: apim
  name: 'appinsights'
  properties: {
    loggerType: 'applicationInsights'
    resourceId: appInsightsId
    credentials: { connectionString: appInsightsConnectionString }
  }
}

resource diagnostics 'Microsoft.ApiManagement/service/diagnostics@2023-09-01-preview' = {
  parent: apim
  name: 'applicationinsights'
  properties: {
    loggerId: logger.id
    alwaysLog: 'allErrors'
    // W3C trace context, so gateway spans join the same trace as the orchestrator's spans.
    httpCorrelationProtocol: 'W3C'
    sampling: { samplingType: 'fixed', percentage: 100 }
    metrics: true
  }
}

resource orchestratorBackend 'Microsoft.ApiManagement/service/backends@2023-09-01-preview' = {
  parent: apim
  name: 'orchestrator'
  properties: {
    protocol: 'http'
    url: 'https://${orchestratorFqdn}'
  }
}

resource modelsBackend 'Microsoft.ApiManagement/service/backends@2023-09-01-preview' = if (!isConsumption) {
  parent: apim
  name: 'foundry-models'
  properties: {
    protocol: 'http'
    url: '${foundryEndpoint}openai'
    circuitBreaker: {
      rules: [
        {
          name: 'throttled-or-failing'
          failureCondition: {
            count: 3
            interval: 'PT1M'
            statusCodeRanges: [
              { min: 429, max: 429 }
              { min: 500, max: 599 }
            ]
          }
          tripDuration: 'PT30S'
          acceptRetryAfter: true
        }
      ]
    }
  }
}

resource assistantApi 'Microsoft.ApiManagement/service/apis@2023-09-01-preview' = {
  parent: apim
  name: 'assistant'
  properties: {
    displayName: 'StoreOps Assistant'
    path: 'assistant'
    protocols: ['https']
    subscriptionRequired: false // callers are identified by their Entra token, not a shared key
    apiType: 'http'
  }
}

resource chatOperation 'Microsoft.ApiManagement/service/apis/operations@2023-09-01-preview' = {
  parent: assistantApi
  name: 'chat'
  properties: {
    displayName: 'Ask the assistant'
    method: 'POST'
    urlTemplate: '/v1/chat'
  }
}

resource meOperation 'Microsoft.ApiManagement/service/apis/operations@2023-09-01-preview' = {
  parent: assistantApi
  name: 'me'
  properties: {
    displayName: 'Who am I'
    method: 'GET'
    urlTemplate: '/v1/me'
  }
}

resource assistantPolicy 'Microsoft.ApiManagement/service/apis/policies@2023-09-01-preview' = {
  parent: assistantApi
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: isConsumption
      ? loadTextContent('../apim/assistant-api.consumption.policy.xml')
      : loadTextContent('../apim/assistant-api.policy.xml')
  }
  dependsOn: [tenantIdValue, apiAudienceValue, webOriginValue, orchestratorBackend]
}

resource modelsApi 'Microsoft.ApiManagement/service/apis@2023-09-01-preview' = if (!isConsumption) {
  parent: apim
  name: 'models'
  properties: {
    displayName: 'Foundry models'
    path: 'models/openai'
    protocols: ['https']
    subscriptionRequired: false
    apiType: 'http'
  }
}

resource chatCompletions 'Microsoft.ApiManagement/service/apis/operations@2023-09-01-preview' = if (!isConsumption) {
  parent: modelsApi
  name: 'chat-completions'
  properties: {
    displayName: 'Chat completions'
    method: 'POST'
    urlTemplate: '/deployments/{deployment-id}/chat/completions'
    templateParameters: [
      { name: 'deployment-id', type: 'string', required: true }
    ]
  }
}

resource embeddings 'Microsoft.ApiManagement/service/apis/operations@2023-09-01-preview' = if (!isConsumption) {
  parent: modelsApi
  name: 'embeddings'
  properties: {
    displayName: 'Embeddings'
    method: 'POST'
    urlTemplate: '/deployments/{deployment-id}/embeddings'
    templateParameters: [
      { name: 'deployment-id', type: 'string', required: true }
    ]
  }
}

resource modelsPolicy 'Microsoft.ApiManagement/service/apis/policies@2023-09-01-preview' = if (!isConsumption) {
  parent: modelsApi
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: loadTextContent('../apim/models-api.policy.xml')
  }
  dependsOn: [tenantIdValue, workloadClientIdValue, modelsBackend]
}

output gatewayUrl string = apim.properties.gatewayUrl
// Set STOREOPS_OPENAI_ENDPOINT to this to route model calls through the gateway.
output modelsEndpoint string = isConsumption ? '' : '${apim.properties.gatewayUrl}/models'
