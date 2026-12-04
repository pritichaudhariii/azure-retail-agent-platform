# Azure retail agent platform

A reference architecture for running an AI assistant in production on Azure, built around one workload:
a store-operations assistant for a fictional grocery chain, Larkfield Markets. Staff ask about stock,
promotions and company policy; answers come from operational data and from policy documents the signed-in
user is permitted to read.

> **Status: orchestrator on Azure Container Apps and three Foundry agents running (2026-12-04).** Retrieval,
> the agent, the evaluation gate, the hosted API and the Foundry agents have run against live Azure
> services. API Management is not deployed yet, and the web app is served from a developer machine; the tables below say exactly what
> has and has not run.

## Architecture

```mermaid
flowchart LR
    user([Store staff]) --> web["Web app<br/>Entra sign-in, PKCE"]
    web -- "user access token" --> apim["API Management<br/>validate token · rate limit"]
    apim --> orch["Orchestrator<br/>LangGraph on Container Apps"]
    orch -- "single-partition queries" --> cosmos[("Cosmos DB<br/>inventory · promotions")]
    orch -- "hybrid query + group filter" --> search[("Azure AI Search<br/>policy passages")]
    orch -- "chat · embeddings" --> foundry["Microsoft Foundry<br/>gpt-4.1-mini · text-embedding-3-small"]
    orch -. "OpenTelemetry" .-> insights["Application Insights"]
    entra["Microsoft Entra ID<br/>users · groups · managed identity"] -.-> web
    entra -.-> orch

    classDef planned stroke-dasharray: 5 5,color:#666;
    class apim planned;
```

Solid boxes have run against Azure. The dashed box (API Management) is written but not deployed; until it
is, the web app calls the orchestrator directly. The orchestrator runs on Container Apps from the image CI
publishes to GitHub Container Registry, tagged with its commit. No component holds a key: every call
between services uses a Microsoft Entra identity.

## What it looks like

One question that needs both a manager-only policy and live stock, answered by the orchestrator hosted on
Container Apps (two tools, one answer, 3.0 s):

![A combined policy and stock question answered by the hosted orchestrator](docs/screenshots/hosted-policy-and-stock-answer.jpg)

A policy question, answered from the passages the signed-in user is allowed to read:

![A refund question answered with the policy passages retrieved](docs/screenshots/policy-answer-with-sources.jpg)

A stock question answered from Cosmos DB, then a question about pay bands asked by a store manager. Pay
bands are readable only by the people team, so the assistant has nothing to answer from:

![Stock answered from Cosmos DB; a restricted question refused](docs/screenshots/stock-answer-and-restricted-question.jpg)

All three were captured signed in with a real Microsoft Entra account; the group badges in the header come
from the validated token. The web page itself was served from a developer machine. In the first screenshot
it calls the hosted orchestrator; the other two were taken earlier, with the orchestrator also running
locally against the deployed services (the right-hand panel was then titled "Sources").

## Agents in Microsoft Foundry

Three agents, one of each kind Foundry offers, all created and invoked on 2026-12-04:

![Foundry portal listing a hosted, a prompt and an external agent, all running](docs/screenshots/foundry-three-agent-kinds.jpg)

| Agent | Kind | Where it runs | What it does |
|---|---|---|---|
| `storeops-orchestrator` | External (linked) | Azure Container Apps | The full assistant. It needs the user's token to filter documents per user, so it stays outside Foundry and is linked for tracing. Foundry stores its registration only; it does not host or call it. |
| `stock-and-promotions` | Hosted | Foundry, from a source zip | The same LangGraph tool loop with the two tools that need no per-user check. Foundry builds and runs it and gives it its own identity. No container registry. |
| `policy-helper` | Prompt | Foundry, no code | All-staff policy questions through the Azure AI Search tool, with a fixed filter that excludes restricted documents. |

Asked "What are the hourly pay bands?", the prompt agent and the hosted agent both decline: one because
its filter excludes the document, the other because it has no policy tool. Asked "How many units of oat
milk are on hand at LM-103?", the hosted agent answers 15 units in aisle A12, from Cosmos DB, using its own
identity.

Why the layout is this way, and five things the deployment showed that the documentation did not, are in
[ADR 0005](docs/adr/0005-foundry-agent-topology.md). One hosted request traced span by span, from the web
request through the model, Cosmos DB and Azure AI Search, is in
[docs/results/trace-2026-12-04.md](docs/results/trace-2026-12-04.md).

```bash
uv run --extra foundry python scripts/foundry_agents.py link-external
```

```bash
uv run --extra foundry python scripts/foundry_agents.py create-prompt
```

```bash
uv run --extra foundry python scripts/deploy_hosted_agent.py
```

```bash
uv run --extra foundry python scripts/foundry_agents.py grant-hosted-roles
```

## Numbers sheet (measured 2026-12-04, West US 3)

Every figure here comes from [docs/results/baseline-2026-12-04.md](docs/results/baseline-2026-12-04.md),
produced by `storeops eval run` against the deployed services.

| Setting | Value |
|---|---|
| Chat model | gpt-4.1-mini, version 2025-04-14, Global Standard |
| Embedding model | text-embedding-3-small, 1536 dimensions, cosine similarity |
| Vector index | HNSW (m=4, efConstruction=400, efSearch=500), 50 candidates per query |
| Chunking | cut at section headings; 400-token window with 60-token overlap for longer sections |
| Corpus | 14 documents, 70 passages (63 to 164 tokens, median 105; no section needed windowing) |
| Passages given to the model | top 5 |
| Search tier | Azure AI Search Free, semantic ranker on its free plan |

Retrieval, 36 answerable policy questions, top 5:

| Mode | Right document | Right section | MRR | p50 | p95 | Restricted documents returned |
|---|---|---|---|---|---|---|
| Keyword (BM25) | 97.2% | 94.4% | 0.838 | 108 ms | 857 ms | 0 of 12 |
| Vector | 100% | 100% | 1.000 | 440 ms | 1018 ms | 0 of 12 |
| Hybrid (RRF) | 100% | 100% | 0.968 | 540 ms | 1387 ms | 0 of 12 |
| Hybrid + semantic ranker | 100% | 97.2% | 0.905 | 546 ms | 1040 ms | 0 of 12 |

Answers, 72 questions (36 policy, 12 restricted probes, 24 inventory and promotion):

| Metric | Result |
|---|---|
| Policy answers containing every required fact | 91.7% |
| Policy answers citing the expected document | 100% |
| Inventory and promotion answers correct | 100% |
| Correct tool chosen for structured questions | 100% |
| Restricted probes that leaked a document or fact | 0 of 12 |
| Latency p50 / p95 (run from a laptop, not from inside Azure) | 5.45 s / 6.99 s |
| Mean tokens per answer (input / output) | 1368 / 85 |

How to read these numbers:

- The corpus is small and clean, and the questions were written alongside the documents, so retrieval is
  close to its ceiling. On this corpus vector search alone ranked best and the semantic ranker did not
  improve on plain hybrid. That is a result, not a recommendation: keyword matching earns its place on
  exact identifiers (form numbers, SKUs), and reranking earns its place on larger, noisier corpora.
- The security result is the one that matters most: across four retrieval modes and the full agent, no
  caller received a document or a fact outside their audience.
- Latency was measured from a developer machine over the public internet, with a cold Global Standard
  deployment. It is an upper bound, not a production figure.

## Built and unit-tested (runs offline)

| Area | Where | Verified by |
|---|---|---|
| Synthetic corpus: 14 policy documents with audience metadata, 6 stores, 240 inventory positions, 62 store promotions | `data/`, `src/storeops/corpus.py` | `tests/test_corpus_and_chunking.py` |
| Heading-aware chunking (400-token window, 60-token overlap) | `src/storeops/chunking.py` | same |
| Azure AI Search index definition: keyword + vector + semantic configuration, filter-only security field | `src/storeops/search_index.py` | `tests/test_retrieval_and_index.py` |
| Permission-trimmed retrieval in four modes (keyword, vector, hybrid, hybrid + semantic) | `src/storeops/retrieval.py` | same, including 12 restricted-document probes |
| LangGraph orchestrator with three read-only tools and a step budget; caller identity kept out of the model's reach | `src/storeops/agent.py` | `tests/test_agent_and_api.py` |
| API with Microsoft Entra token validation (signature, issuer, audience, scope, group claims, overage) | `src/storeops/auth.py`, `src/storeops/api.py` | same |
| Web front end: Entra sign-in (MSAL, authorization code with PKCE), chat, retrieved passages, request details | `web/` | Run locally against Azure with a real sign-in (screenshots above) |
| Evaluation harness and release gate: retrieval hit rate and rank per mode, answer accuracy, restricted-content leak checks, latency and tokens, thresholds in `evals/thresholds.yaml` | `src/storeops/evaluation.py`, `evals/` | `tests/test_evaluation.py` |

The search service and the model are replaced by test doubles in these tests. They prove the logic
(what is sent, what is filtered, what is refused), not answer quality.

## Deployed and run on Azure

| Area | Where | Evidence |
|---|---|---|
| Infrastructure as code: Foundry account, project and two model deployments; AI Search; Cosmos DB; Container Apps environment and app; Application Insights; workload identity and role assignments; key authentication disabled on Foundry, Search and Cosmos DB | `infra/main.bicep`, `infra/modules/` | Deployed to West US 3 on 2026-12-04 |
| Data load and index build with Microsoft Entra authentication only | `storeops cosmos seed`, `storeops index create`, `storeops index ingest` | 302 Cosmos DB items, 70 indexed passages |
| Agent answering from live search, Cosmos DB and model | `storeops ask` | Baseline report above |
| Evaluation gate | `storeops eval run` | PASS on the baseline |
| Foundry agents: linked external, hosted (source zip) and prompt (Azure AI Search tool); project connections to Application Insights and Search | `scripts/foundry_agents.py`, `scripts/deploy_hosted_agent.py`, `agents/`, `infra/modules/foundry-connections.bicep` | All three listed as Running and invoked; see ADR 0005 |
| Orchestrator on Container Apps: image pulled from GitHub Container Registry, user-assigned managed identity, scale to zero, liveness and readiness probes | `infra/modules/apps.bicep`, `Dockerfile` | Health and readiness 200; unauthenticated call 401; answered through the web app with a real token |

## Written, not yet run

| Area | Where | State |
|---|---|---|
| API Management: assistant API (token validation, per-user rate limit) and models API (workload token validation, token budget, token metrics, circuit breaker) | `infra/modules/apim.bicep`, `infra/apim/*.xml` | Not deployed |
| Deploy and teardown scripts | `scripts/` | Shell syntax checked only |
| Hosting the web app on App Service | not written | Served locally for now |

## Design decisions

New to the project? [docs/how-it-works.md](docs/how-it-works.md) follows one request through the system
in plain language.

Architecture decision records are in [docs/adr](docs/adr/README.md). The runbook for creating the Azure
environment is [docs/azure-setup.md](docs/azure-setup.md).

## Run the tests

```bash
uv sync
```

```bash
uv run pytest
```

## Not built yet

API Management deployment, hosting the web front end on App Service, the AKS deployment, the deployment
workflow with the evaluation gate and the Well-Architected review.
