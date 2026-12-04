# Architecture decision records

Each record states one decision, the alternatives that were considered, and what the decision costs. A
record is written when there is code behind it. Measured evidence is added after deployment; until then the
record says so.

## Written

| # | Decision | In one line |
|---|---|---|
| [0001](0001-identity-and-document-permissions.md) | Identity and document permissions | Entra tokens validated in the API; per-passage group IDs filtered by the search service before ranking; fail closed. |
| [0002](0002-retrieval-design.md) | Retrieval design | Hybrid retrieval and reranking run inside Azure AI Search in one request, not composed in application code. |
| [0003](0003-agent-tool-boundary.md) | Agent and tool boundary | One LangGraph loop, three narrow read-only tools, validated arguments, a step budget, identity outside the model. |
| [0004](0004-operational-data-store.md) | Operational data store | Cosmos DB for NoSQL partitioned by store, Entra-only access; when Azure SQL would be the better choice. |
| [0005](0005-foundry-agent-topology.md) | Foundry agent topology | One linked external agent, one hosted agent, one prompt agent, and what running each one showed. |

## To be written once there is evidence

These decisions depend on deployments that have not happened yet. They will be recorded with the
measurements that support them, not before.

- **Compute choice.** Container Apps, AKS and App Service for the same container: what each was used for
  and why, with cold-start, latency and cost observations.
- **API gateway design.** API Management in front of the assistant: token validation, per-user rate limits,
  token limits and token metrics, and the tier chosen.
- **Release gate.** What the pipeline measures before a revision takes traffic, the thresholds, and what
  happens on failure.
