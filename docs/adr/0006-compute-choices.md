# ADR 0006: Compute choices

## Status

Accepted. The orchestrator runs on Azure Container Apps and the stock-and-promotions agent runs as a
Foundry hosted agent; both were deployed and invoked on 2026-12-04. Hosting the web front end on App
Service is being deployed and is not yet evidenced. AKS was not deployed.

## Context

The system has three pieces of code to run:

- the orchestrator, a stateless HTTP service that validates the user's token and runs the tool loop;
- the stock-and-promotions agent, the same tool loop with two tools and no per-user data;
- the web front end, a static single-page app that holds no secret.

Usage is bursty and mostly idle, as it would be for an internal tool used during store hours. The
environment runs on free tiers, so a standing compute charge has to be justified. The team that would own
this is assumed to be small and without a platform group.

## Decision

**Orchestrator: Azure Container Apps.**

- It is one stateless container behind HTTPS. Container Apps runs it without a cluster to patch or size.
- It scales to zero when idle and out on concurrent requests (0 to 3 replicas here).
- Revisions are immutable and can be run side by side, which is what a gated rollout needs.
- A user-assigned managed identity is attached to the app, so every outbound call is keyless.
- The image is pulled from a public GitHub Container Registry package, tagged with the commit. No Azure
  Container Registry is needed, so there is no registry charge.

**Stock-and-promotions agent: Foundry hosted agent, deployed from source.**

- The platform builds the environment from `requirements.txt` and runs the code behind the Responses
  protocol. There is no image to build and no registry.
- The agent gets its own Microsoft Entra identity, separate from the orchestrator's.
- Compute is deprovisioned after an idle timeout, so an unused agent costs nothing to keep.
- It sits beside the other agents in Foundry for tracing and evaluation.

**Web front end: App Service, Free tier.**

- The app is static files. App Service serves them from the Linux Node image's static server.
- Azure Static Web Apps would fit a static site equally well, with a global edge and built-in preview
  environments. Choose Static Web Apps when the front end stays static and benefits from the edge. Choose
  App Service when the front end is expected to grow a server side, for example a backend-for-frontend
  that keeps tokens out of the browser, or when the organization already standardizes on App Service plans.
  App Service is used here for the second reason: it is the more likely home for the next step.

**AKS: not used.** It needs paid virtual machine nodes, and nothing in this workload needs a cluster.

Observed while running these choices:

- One request through the hosted orchestrator took 2.9 s end to end, of which 1.7 s was two model calls.
  Compute overhead was not a visible share of it.
- On the first deployment of a new revision, the Container Apps endpoint returned 404 briefly and then 200
  while the revision started. With scale to zero, the first request after idle also waits for a replica.
- The hosted agent's build from source took about four minutes from upload to active.
- The hosted agent's identity had no data-plane access after deployment; its roles had to be granted
  afterward (see ADR 0005).

## Alternatives considered

**AKS for the orchestrator.** AKS becomes the right answer when the workload needs something Container
Apps does not expose:

- custom networking or a service mesh with policy between services;
- operators and custom resource definitions, for example for a database or queue run in the cluster;
- GPU node pools for self-hosted models;
- many teams sharing one platform with namespaces, quotas and a common ingress;
- strict pod-level controls: security contexts, network policies, admission control.

None of those apply to one stateless service. Moving to AKS would change the identity mechanism (workload
identity federation on a service account instead of attaching the identity to the app), add an ingress
controller and certificate management, and add node pool sizing and upgrades. The container image, the
health and readiness probes and the environment variables would stay the same, which is the reason to keep
the service a plain container now.

**App Service for the orchestrator.** It runs containers and has managed identity, but it does not scale
to zero on the plans that support always-ready instances, and its revision and traffic-splitting model is
slots rather than immutable revisions. Reasonable for a steadily used API; less so for a mostly idle one.

**Azure Functions.** A fit for short event-driven work. The orchestrator holds a request open for several
seconds across multiple model and tool calls, and benefits from a long-lived process with cached tokens
and clients.

**Hosting the orchestrator in Foundry as well.** Rejected in ADR 0005: the platform does not forward the
caller's `Authorization` header to a hosted agent, and per-user document permissions depend on it.

**A container image for the hosted agent.** Supported, but it requires Azure Container Registry. The
source route needs no registry.

## Consequences

- No cluster and no registry to operate. The only compute settings are the scale rule and the probes.
- Cold start is part of the design. A user-facing deployment would set a minimum of one replica and accept
  that cost.
- The orchestrator's ingress is public; it relies on token validation rather than network placement.
  Restricting ingress to the gateway is listed in the Well-Architected review.
- The same image can move to AKS without change if one of the triggers above appears. That migration has
  not been tried.
- **To be measured:** cold-start time for the orchestrator after scale to zero, and the hosted agent's
  first-request latency after idle deprovisioning.
