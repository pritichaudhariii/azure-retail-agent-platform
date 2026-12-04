# ADR 0003: Agent and tool boundary

## Status

Accepted. Implemented in `src/storeops/agent.py`, covered by `tests/test_agent_and_api.py` with a scripted
model, and run on Azure with gpt-4.1-mini.

**Measured 2026-12-04** on 72 questions ([baseline report](../results/baseline-2026-12-04.md)): the correct
tool was chosen for all 24 inventory and promotion questions, mean usage was 1368 input and 85 output tokens
per answer, and no run reached the step limit.

## Context

The assistant answers three kinds of question: stock at a store, promotions on a date, and company policy.
The first two have exact answers in operational data. The third is text retrieval with per-user
permissions. A model that is free to decide how to reach the data is the largest source of risk in the
system: it can be talked into a different query, a different store, or a different identity.

## Decision

A single LangGraph tool-calling loop with three tools, each read-only and narrow:

| Tool | Arguments the model controls | Backend |
|---|---|---|
| `check_inventory` | `store_id`, `product` | Cosmos DB, one partition |
| `list_promotions` | `store_id`, `on_date`, optional `department` | Cosmos DB, one partition |
| `search_policies` | `query` | Azure AI Search, filtered by the caller's groups |

Rules the code enforces:

- **Arguments are validated before any backend call.** An unknown store returns the list of valid stores.
  A date that is not ISO format is returned to the model as an error. The model can correct itself; the
  backend never sees the bad input.
- **Queries are fixed and parameterized.** The model supplies values, never query text. Each lookup is
  scoped to one `store_id` partition and capped at 20 rows.
- **Identity is not a tool argument.** `search_policies` reads the caller's groups from the run
  configuration (ADR 0001). Extra arguments a model invents are not part of the tool schema.
- **The loop has a step budget.** The graph router counts model turns and ends the run when `max_steps`
  (default 8) is reached. A run that ends on an unanswered tool request returns a fixed refusal, not a
  partial answer.
- **Structured questions go to the data store, not the vector index.** "How many are on hand" is a lookup
  with one right answer. Embedding inventory rows would return the nearest row, which is not the same thing.
- **Answers come from tool results.** The system prompt requires a `[doc_id#Section]` citation for each
  policy claim and a plain "could not find it" when the tools return nothing. Citations returned by the API
  are taken from the passages the tool actually retrieved, not parsed from the model's text.

## Alternatives considered

- **Let the model write the query** (SQL or a search filter). Flexible, and it moves the security boundary
  into prompt text. One successful injection reads another partition or drops the filter.
- **One general tool** ("look up anything"). Fewer tool definitions, but the argument becomes free text
  that some other component has to interpret, and traces no longer show what was asked of which system.
- **Multiple agents from the start** (a router plus specializts). Justified when the tool set is large or
  the specializts are owned by different teams. With three tools it adds model calls and latency for no
  gain. The topology across Microsoft Foundry agent kinds will be recorded in a later ADR once it is built.

## Consequences

- Each tool call is one span with a small, typed input, so a trace reads as a sequence of decisions.
- Adding a capability means adding a tool with its own validation and tests, not widening an existing one.
- The agent cannot answer questions that need a join across stores or free-form analysis. That is
  deliberate; such questions belong to a reporting system.
- The step budget bounds cost per request. A question that needs more than eight model turns is refused.
- The tools are read-only. Any future write action (placing an order, changing a price) needs its own
  decision record covering authorization and approval.
