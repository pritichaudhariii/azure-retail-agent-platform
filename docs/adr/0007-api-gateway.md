# 0007. API Management as the front door, and what the free tier can and cannot enforce

## Status

Accepted. API Management is deployed on the Consumption tier in front of the orchestrator and was exercised
on 2026-12-04. The Developer-tier policies (per-user rate limit, model gateway with token limits) are
written and compile, and have **not** been deployed.

## Context

The web app needs one stable address, and the platform needs one place to reject bad requests before they
reach application code. For AI workloads a gateway is also where token budgets and usage metering belong,
because they must hold across every caller of a model deployment.

This environment runs on free tiers. API Management's Consumption tier has no standing cost (the first
million calls a month are free), but it supports fewer policies than the dedicated tiers.

## Decision

Deploy API Management with two policy sets, selected by tier in `infra/modules/apim.bicep`:

| Capability | Consumption (deployed) | Developer and above (written, not deployed) |
|---|---|---|
| Validate the Microsoft Entra token at the edge (tenant, audience, `Assistant.Ask` scope) | Yes | Yes |
| CORS limited to the one web origin | Yes | Yes |
| Per-user rate limit keyed on the token's object ID (`rate-limit-by-key`) | Not supported on this tier | Yes |
| Model gateway: workload token check, tokens-per-minute budget (`llm-token-limit`), token metrics, circuit breaker | Not supported on this tier | Yes |

The orchestrator validates the token again. The gateway is a first filter, not the only one.

## Evidence

Measured against the deployed gateway:

- A request with no token and a request with a malformed token were both rejected by the gateway with
  `401` and the policy's own message, before reaching the orchestrator.
- A browser preflight from the web app's origin received `Access-Control-Allow-Origin` for that origin; a
  preflight from another origin received no such header.
- A signed-in request from the hosted web app travelled web app → gateway → orchestrator and was answered
  (screenshots in the README).

## Alternatives considered

- **No gateway; call the orchestrator directly.** Simpler, and how the first slice ran. It leaves no
  single place for throttling, metering or swapping the backend.
- **Developer tier from the start.** Enables every policy in this repository, at a standing cost. Not
  chosen for a free-tier environment.
- **Enforce token budgets in application code.** Possible, but each workload would then police itself; a
  budget that a caller can skip is not a budget.

## Consequences

- On the Consumption tier there is no per-user throttling and no token budget. A production deployment
  needs a tier that supports them; the policies are ready.
- The orchestrator's own endpoint is still reachable from the internet. It rejects requests without a
  valid token, but locking its ingress to the gateway needs network integration that the Consumption tier
  does not offer.
- The Consumption tier scales to zero, so the first request after idle pays a cold start at the gateway
  as well as at the container app.
