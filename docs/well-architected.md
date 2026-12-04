# Well-Architected review

This is an evaluation environment built on free tiers in a single region. That choice keeps the cost at
zero when idle, and it also means several things a production system needs are absent by design: there is
no SLA on the search tier, no network isolation, no second region and no load test. This review separates
what is in place and evidenced from what is missing here and what production would require. Nothing below
is claimed unless it was deployed or measured; the evidence is in the README, `docs/results/` and the
decision records.

## Reliability

| What is in place (and evidence) | Gap in this environment | What production would need |
|---|---|---|
| The orchestrator is stateless and runs on Container Apps with liveness (`/healthz`) and readiness (`/readyz`) probes; both returned 200 after deployment. | Single region. A regional outage takes the whole system down. | A second region for the stateless tier and a decision per data store on replication and failover. |
| Scale rule from 0 to 3 replicas on concurrent requests. | Scale to zero means the first request after idle waits for a replica. During the first revision startup the endpoint returned 404 briefly, then 200. | A minimum of one replica (or more) on the user-facing path, and a measured cold-start budget. |
| The agent loop has a step budget enforced in the graph; a run that does not converge returns a refusal instead of looping. Covered by a unit test. | No load test has been run. Behavior under concurrent users is unknown. | A load test against expected peak, with model quota (tokens per minute) sized from it. |
| Model calls have a 30-second timeout and two retries. | The Free search tier has one replica and no SLA. | A search tier with at least two replicas for query SLA (three for read-write). |
| Authentication fails closed: a missing or oversized group list is rejected, and unreachable signing keys return 503 rather than 401. Covered by unit tests. | One model deployment. A throttled or failed deployment has no fallback. | A second deployment behind the gateway's backend pool, with the circuit breaker that is already written in the gateway template. |
| The infrastructure is reproducible from Bicep; the environment was redeployed several times from the template. | No backup or restore has been exercised. The data set is synthetic and regenerated from a seed. | Backup policy and a tested restore for the operational store; a re-index runbook for search. |

## Security

| What is in place (and evidence) | Gap in this environment | What production would need |
|---|---|---|
| Microsoft Entra ID is the only way in. Key authentication is disabled on Foundry, Azure AI Search and Cosmos DB in the template. | All service endpoints are public. Access is controlled by identity only, not by network. | Private endpoints and a virtual network for Foundry, Search and Cosmos DB; public network access disabled. |
| One user-assigned managed identity for the orchestrator, with narrow data-plane roles: model use, search index read, Cosmos DB read. | The orchestrator's ingress is public. It validates tokens itself, but it is reachable without passing through the gateway. | Ingress restricted to the gateway, or internal ingress with the gateway inside the network. |
| User tokens are validated in the API: signature, issuer, audience, expiry, scope and group claims, with unit tests for each failure. Token validation at the gateway is written; the gateway deployment is in progress. | Per-user rate limiting is not enforced on the Consumption gateway tier, which does not support it. | A gateway tier that supports per-user rate limits and model token limits. |
| Document permissions are enforced inside the search service: a group filter applied before ranking on both the keyword and vector legs. The filter field is not retrievable. | Permission changes are not instant: group changes apply at the user's next token, and audience changes need re-ingestion. | A defined maximum staleness, short token lifetimes for sensitive audiences, and an ingestion trigger on permission change. |
| Zero restricted documents returned on 12 probes in each of four retrieval modes, and zero restricted facts in 12 answered probes. Any leak fails the release gate regardless of thresholds. | The probe set is small and written by the same author as the corpus. | An independently written red-team set, run on every release, plus prompt-injection tests against tool results. |
| The caller's identity never passes through the model; the search tool exposes only the query text. Covered by a unit test. | The Application Insights connection string is stored as a project connection credential and a Container Apps secret. It permits telemetry ingestion only. | Entra-authenticated telemetry ingestion with local authentication disabled on the telemetry resource. |
| No secrets in the repository. The history was scanned for identifiers before the repository was made public. | The hosted agent's identity is granted its roles by a script after first deployment, because the identity does not exist earlier. | That step in the deployment pipeline, with the assignments reviewed like any other access change. |
| Token validation errors return a generic message to the caller; the reason is logged. | No content filtering configuration beyond the model deployment defaults; no audit of who asked what beyond traces. | Explicit content filter policy, and a retention and access policy for traces that contain user questions. |

## Cost Optimization

| What is in place (and evidence) | Gap in this environment | What production would need |
|---|---|---|
| Free tiers where they exist: Azure AI Search Free, Cosmos DB free tier, Container Apps consumption with scale to zero, the image pulled from a public registry so there is no registry charge. | Free tiers carry limits that a real workload would exceed (one search replica, a semantic ranker quota, shared database throughput). | Tiers sized from measured load, reviewed after the first month of real usage. |
| Log Analytics ingestion is capped at 1 GB per day in the template, so a logging fault cannot become a bill. | The cap would drop telemetry during an incident, when it is most needed. | Sampling for high-volume spans instead of a hard cap, with an alert before the cap. |
| Token use is measured: a mean of 1368 input and 85 output tokens per answer on the 72-question baseline. | No per-user or per-application cost attribution. The token-metric policy is written for the gateway but needs a tier that supports it. | Token metrics by application emitted at the gateway, and a showback report. |
| Budget alerts are set on the subscription. | Alerts notify; they do not stop spend. | Budgets per environment with an owner, and action groups for the thresholds that matter. |
| The model is the small tier of its family, chosen because it passed the gate. | No comparison against a cheaper or larger model on the same questions. | The gate run per candidate model, so the choice is a measured trade of quality against price. |

Back-of-envelope cost per 1,000 answers. Prices are deliberately left as variables; take them from the
current Azure pricing page for the chosen model, deployment type and region.

```
P_in   = price per 1,000,000 input tokens of the chat model
P_out  = price per 1,000,000 output tokens of the chat model
P_emb  = price per 1,000,000 tokens of the embedding model
T_q    = tokens in one embedded query (a short question; measure it)

chat cost per 1,000 answers      = 1000 x (1368 x P_in + 85 x P_out) / 1,000,000
embedding cost per 1,000 answers = 1000 x share_policy x T_q x P_emb / 1,000,000
```

`share_policy` is the fraction of questions that call the policy search (stock and promotion questions do
not embed anything). Input tokens dominate: the 1368 includes the system prompt, tool definitions and five
retrieved passages, so the first levers are fewer or shorter passages and prompt caching, not a different
model.

## Operational Excellence

| What is in place (and evidence) | Gap in this environment | What production would need |
|---|---|---|
| All infrastructure is in Bicep, including role assignments and the Foundry project's connections. The template compiles in CI and has been deployed repeatedly. | One environment. There is no separation of development, test and production. | Separate environments from the same template with different parameters, promoted in order. |
| CI on every push: lint, format check, unit tests, Bicep compile, and a container image published and tagged with the commit. | The evaluation gate is a command (`storeops eval run`) that exits non-zero on failure. Wiring it into an automated deployment is in progress. | The gate as a required step before a revision takes traffic, with rollback on failure. |
| The deployed image is pinned by commit SHA, so a running revision traces back to a commit. | Deployment is a manual template run. | A pipeline with federated credentials (no stored secret) that deploys the image CI just built. |
| End-to-end tracing with OpenTelemetry into Application Insights; one hosted request is documented span by span. Agent failures during setup were diagnosed from the `exceptions` table. | No alerts are defined. Nobody is notified when error rate or latency rises. | Alerts on availability, error rate, p95 latency and model throttling, defined in the template. |
| Three Foundry agents share one trace store, with the externally run orchestrator linked by its agent ID. | The hosted agent's role grant is a scripted manual step. | The grant automated in the pipeline after the agent's first deployment. |
| A teardown script deletes the resource group and purges soft-deleted resources. | Syntax-checked only; it has not been run. | Teardown exercised as part of ephemeral environment testing. |
| Decision records capture why each choice was made and what running it showed, including failures. | No runbooks for incidents. | Runbooks for the known failure modes: model throttling, search unavailable, permission drift. |

## Performance Efficiency

| What is in place (and evidence) | Gap in this environment | What production would need |
|---|---|---|
| One hosted request traced at 2.9 s: two model calls 1.7 s, retrieval 0.7 s (embedding 0.25 s, search 0.28 s), Cosmos DB lookup 22 ms. | One request is an observation, not a distribution. No load test has been run. | A load test reporting p50, p95 and p99 at expected concurrency, repeated on each significant change. |
| The two tool calls in that request ran in parallel, starting 3 ms apart. | Global Standard model deployments have variable latency; nothing here bounds it. | A latency objective and, if needed, a deployment type with more predictable latency for the user-facing path. |
| Retrieval measured on 36 questions (from a developer machine): hybrid p50 540 ms and p95 1387 ms; hybrid with semantic ranking p50 546 ms and p95 1040 ms. | Those figures include the embedding call and public-internet round trips; they are upper bounds, not service latency. | The same measurement from inside the region, separated into embedding and search time. |
| The security filter is applied before the vector search (`preFilter`), so restricted passages are excluded before nearest-neighbor ranking rather than after. | No caching of embeddings, search results or answers. Repeated questions pay full cost. | Query embedding cache and, where answers are stable, a short-lived response cache keyed by question and audience. |
| Every operational lookup is a single-partition query on the store ID. | Request charge (RU) per lookup has not been recorded. | RU per query tracked, and throughput sized from it. |
| Answers on the full baseline took 5.45 s at p50 and 6.99 s at p95 when run from a developer machine; the hosted request was about half that. | Responses are returned whole, not streamed. | Streaming responses so the first words arrive early. |

## If this went to production, in order

1. **Close the network.** Private endpoints for Foundry, Search and Cosmos DB, and orchestrator ingress
   reachable only through the gateway.
2. **Put the gate in the pipeline.** Deploy with federated credentials, run the evaluation against the new
   revision before it takes traffic, and roll back automatically on failure.
3. **Move the gateway to a tier that enforces limits.** Per-user rate limits, model token limits and token
   metrics by application.
4. **Size and harden the data tier.** A search tier with replicas and an SLA, Cosmos DB throughput sized
   from measured RU, backup and a tested restore.
5. **Run a load test and set objectives.** Latency and availability objectives, a minimum replica count,
   and model quota sized from the test.
6. **Add alerts and runbooks.** Error rate, latency, throttling and permission drift, each with an owner
   and a documented response.
7. **Broaden the evaluation.** An independently written question set, a judged groundedness score, and
   injection tests against tool results.
