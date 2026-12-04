# 0005. Three agent kinds in Microsoft Foundry, each used for what it is good at

## Status

Accepted. All three agents were created and invoked on 2026-12-04 (West US 3).

## Context

Foundry Agent Service offers prompt agents (configuration only), hosted agents (your code, run by the
platform) and lets you link external agents (your code, run elsewhere, registered for observability). The
workload has three kinds of question: policy questions that depend on who is asking, stock and promotion
lookups that do not, and simple all-staff policy questions.

The constraint that decides the layout is identity. The orchestrator must filter policy passages by the
caller's Microsoft Entra groups, so it needs the caller's validated token. Foundry does not forward the
caller's `Authorization` header to a hosted agent, and the prompt agent's Azure AI Search tool applies one
fixed filter to every query.

## Decision

| Agent | Kind | Runs on | Why this kind |
|---|---|---|---|
| `storeops-orchestrator` | External (linked) | Azure Container Apps | Needs the user's token for per-user document permissions, so it stays where the token is validated. Linked into Foundry so its traces and evaluations sit next to the other agents. |
| `stock-and-promotions` | Hosted | Foundry, deployed from a source zip | No per-user data. The same LangGraph tool loop as the orchestrator with two tools, run by the platform with its own identity, scale-to-zero and no container registry. |
| `policy-helper` | Prompt | Foundry, no code | All-staff policy questions only. A fixed filter on the search tool restricts it to documents every employee may read. |

The orchestrator and the hosted agent share one implementation of the tool loop (`storeops.agent`). The
hosted agent's entry point is 60 lines that wrap the graph in `ResponsesHostServer`.

## What running it taught us

These are observations from the deployment, not from documentation.

- **Linking an external agent stores metadata only.** Registration is one call
  (`ExternalAgentDefinition(otel_agent_id=...)`). Foundry matches traces to it by the `gen_ai.agent.id`
  attribute on the `invoke_agent` span, read from the Application Insights resource connected to the
  project. It does not host, proxy or call the agent.
- **A hosted agent's identity starts with no data-plane access here.** The first invocation failed with
  `401 ... lacks the required data action .../OpenAI/deployments/chat/completions/action`. The agent's
  instance identity appears only after the first deployment, so its role assignments cannot be in the
  Bicep template; `scripts/foundry_agents.py grant-hosted-roles` adds them.
- **Calling the model through the project endpoint still failed after granting roles** (`401 Principal
  does not have access to API/Operation`, with both "Cognitive Services OpenAI User" on the account and
  "Foundry User" on the project, after ten minutes). The agent now calls the model deployment on the
  Azure OpenAI endpoint with its own identity, the same path the orchestrator uses. The cause of the
  project-endpoint failure is not established.
- **The prompt agent's search tool needs to read the index definition.** With only "Search Index Data
  Reader" the tool failed with an opaque `tool_user_error`; adding "Search Service Contributor" for the
  Foundry account and project identities fixed it.
- **The search tool's vector modes need an index-side vectorizer.** This index is queried with vectors
  computed by the caller, so the prompt agent uses keyword plus semantic ranking. That is a real
  difference in retrieval from the orchestrator's hybrid query, and a reason not to treat the two as
  interchangeable.
- **Failures surface in Application Insights, not in the response.** The hosted agent returned
  `server_error: An internal error occurred`; the actual exception was in the `exceptions` table under the
  agent's role name.

## Alternatives considered

- **Host the orchestrator in Foundry too.** Rejected for now: without the caller's token inside the agent,
  per-user permissions would have to be re-implemented from forwarded `x-client-*` headers, which moves a
  security decision onto unsigned input.
- **One prompt agent for everything.** Rejected: a fixed filter cannot express per-user access, and the
  stock lookups need parameterized queries, not search.
- **Container image for the hosted agent.** Works, but requires Azure Container Registry. The source-zip
  route needs no registry and built in about four minutes.

## Consequences

- Three agents share one trace store and one place to look, while only one of them is hosted by Foundry.
- The hosted agent's role assignments are a manual post-deployment step, documented and scripted.
- The prompt agent and the orchestrator can give different answers to the same all-staff question because
  they retrieve differently. An evaluation that compares them on the same questions is to be measured.
