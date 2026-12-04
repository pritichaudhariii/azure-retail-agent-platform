# Azure setup runbook

For the repository owner, on the day the Azure free account is created. Nothing in this repository has been
deployed yet. Every cost below is an estimate to confirm on the Azure pricing page before the resource is
created.

## 1. Before you start

- The free account gives a $200 credit that expires 30 days after sign-up. The clock starts at sign-up, so
  create the account only when the deployment templates in this repository are ready to run.
- A payment card is required for identity verification. A small temporary authorization hold may appear.
- The subscription starts with a spending limit. While the limit is on, the card is not charged; when the
  credit runs out, resources are stopped. **Leave the spending limit on. Do not click "Upgrade".**
- Decide on one region and use it for everything. Model availability differs by region, so the region is
  chosen in step 3 after checking quota.

## 2. Steps only you do

No one else, and no tool, should enter your password, card details or verification codes.

1. Create the account on the Azure free account page at azure.microsoft.com.
2. Install the Azure CLI if it is not installed, then sign in:

```bash
az login
```

3. Confirm which subscription is active:

```bash
az account show --query "{name:name, id:id, state:state}" -o table
```

## 3. First ten minutes checklist

Do these before creating any resource.

- [ ] **Subscription type.** In the portal, open Subscriptions. The offer should read "Free Trial" and the
      overview should show the spending limit as on.
- [ ] **Budget alerts.** In Cost Management, create a budget on the subscription with alerts at $50 and
      $150. Alerts notify; the spending limit is what stops charges.
- [ ] **Model quota.** In the Microsoft Foundry portal, open the quota view for the region you intend to
      use. Check that there is non-zero quota for one small chat model and for `text-embedding-3-small`.
      Free subscriptions are often reported to start with zero model quota. **If quota is zero, stop and
      decide.** Try a second region first. Do not upgrade the subscription by default; upgrading removes
      the spending limit, and that is a decision about money.
- [ ] **Semantic ranking on the free search tier.** Microsoft's pages disagree on whether the free Azure AI
      Search tier accepts semantic queries. After the search service exists, send one semantic query. If it
      is refused, the comparison runs three retrieval modes instead of four, or the service moves to Basic
      for the measurement days only.

Record the outcome of each item. They decide which tiers the deployment uses.

## 4. What will be created, and what it costs

Estimates, to confirm on the pricing page for your region.

| Resource | Tier | Approximate cost |
|---|---|---|
| API Management | Developer | about $1.60/day |
| Container Registry | Basic | about $0.17/day |
| App Service | F1 free plan; B1 if F1 is not usable | $0, or about $0.45/day on B1 |
| Azure AI Search | Free; Basic only if needed | $0, or about $2.50/day on Basic |
| Cosmos DB for NoSQL | Free tier | $0 |
| Container Apps | Consumption | within the monthly free grant at this volume |
| Application Insights and Log Analytics | Pay-as-you-go | within the free 5 GB per month |
| AKS | One node, for a single one-day run | about $1 to $3 in total |
| Model usage (chat and embeddings) | Per token | a few dollars in total |

API Management is the largest fixed cost and the slowest to create (expect 30 to 45 minutes on the
Developer tier). The Consumption tier is cheaper but does not support the token limit policy this project
uses.

Deployment is one script:

```bash
./scripts/deploy.sh
```

## 5. Teardown

Everything is created in one resource group so that one command removes it:

```bash
./scripts/teardown.sh
```

Run it at the end of every working session that will not continue the next day. Then confirm nothing is
left:

```bash
az group list -o table
```

What stays billable if you forget:

- API Management, the container registry, a Basic search service and an App Service B1 plan are charged by
  the hour whether or not they receive traffic.
- An AKS node pool is charged for its virtual machines until the cluster is deleted.
- Deleted API Management, Key Vault and Foundry (Cognitive Services) resources are soft-deleted. They are
  not billed, but the name stays reserved until purged, which can block a redeploy with the same name.
- Microsoft Entra app registrations and security groups are not in the resource group. They cost nothing
  and are not removed by the teardown script; delete them by hand when the project is finished.

When the 30 days end or the credit is used up, the subscription is disabled. Capture screenshots, trace
exports and evaluation output before that date; the repository should hold the evidence, not depend on the
account still existing.
