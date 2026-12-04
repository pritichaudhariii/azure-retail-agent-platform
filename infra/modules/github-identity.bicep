// Identity for the GitHub Actions release job.
//
// No secret is stored in GitHub. The workflow presents a short-lived token that GitHub issues for a run on
// the main branch of one repository; Microsoft Entra exchanges it for an Azure token (workload identity
// federation). The identity can do exactly what the release needs:
//   * read the data plane the evaluation runs against (model, search index, Cosmos DB)
//   * update the one container app, and attach the workload identity it already uses

param location string
param tags object
param identityName string
@description('Exact subject claim GitHub presents for a run on the main branch. GitHub includes the numeric owner and repository IDs: repo:<owner>@<ownerId>/<repo>@<repoId>:ref:refs/heads/main')
param subject string
param foundryAccountName string
param searchName string
param cosmosName string
param containerAppName string
param workloadIdentityName string

var roles = {
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  searchIndexDataReader: '1407120a-92aa-4202-b7e9-c0e197c71c8f'
  contributor: 'b24988ac-6180-42a0-ab88-20f7382dd24c'
  managedIdentityOperator: 'f1a07417-d97a-45cb-824c-7a7467783830'
}
var cosmosDataReader = '00000000-0000-0000-0000-000000000001'

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: identityName
  location: location
  tags: tags
}

resource federation 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = {
  parent: identity
  name: 'github-main'
  properties: {
    issuer: 'https://token.actions.githubusercontent.com'
    subject: subject
    audiences: ['api://AzureADTokenExchange']
  }
}

resource foundry 'Microsoft.CognitiveServices/accounts@2025-04-01-preview' existing = {
  name: foundryAccountName
}
resource search 'Microsoft.Search/searchServices@2023-11-01' existing = {
  name: searchName
}
resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-05-15' existing = {
  name: cosmosName
}
resource app 'Microsoft.App/containerApps@2024-03-01' existing = {
  name: containerAppName
}
resource workloadIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: workloadIdentityName
}

resource modelAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: foundry
  name: guid(foundry.id, 'github-release', roles.openAiUser)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAiUser)
  }
}

resource searchAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: search
  name: guid(search.id, 'github-release', roles.searchIndexDataReader)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.searchIndexDataReader)
  }
}

resource cosmosAccess 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-05-15' = {
  parent: cosmos
  name: guid(cosmos.id, 'github-release', cosmosDataReader)
  properties: {
    principalId: identity.properties.principalId
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/${cosmosDataReader}'
    scope: cosmos.id
  }
}

resource appAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: app
  name: guid(app.id, 'github-release', roles.contributor)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.contributor)
  }
}

resource identityAttach 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: workloadIdentity
  name: guid(workloadIdentity.id, 'github-release', roles.managedIdentityOperator)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.managedIdentityOperator)
  }
}

output clientId string = identity.properties.clientId
