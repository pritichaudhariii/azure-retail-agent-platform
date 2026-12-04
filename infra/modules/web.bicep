// The web front end on App Service (Linux, Free tier).
// A static single-page app served by the Node image's built-in static server. It holds no secret and
// has no identity: it only hands the user's own token to the API.

param location string
param tags object
param planName string
param siteName string

resource plan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: planName
  location: location
  tags: tags
  kind: 'linux'
  sku: { name: 'F1', tier: 'Free' }
  properties: { reserved: true }
}

resource site 'Microsoft.Web/sites@2023-12-01' = {
  name: siteName
  location: location
  tags: tags
  kind: 'app,linux'
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'NODE|22-lts'
      appCommandLine: 'pm2 serve /home/site/wwwroot 8080 --no-daemon'
      minTlsVersion: '1.2'
      ftpsState: 'Disabled'
      http20Enabled: true
    }
  }
}

output siteName string = site.name
output origin string = 'https://${site.properties.defaultHostName}'
