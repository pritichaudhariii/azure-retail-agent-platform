# 0008. A release only ships after it passes an evaluation against the live data plane

## Status

Accepted. The gate (`storeops eval run`) has run and passed against Azure. The release job that runs it
before deploying is defined in `.github/workflows/ci.yml`; its first run is recorded in the README.

## Context

A change to a prompt, a tool description or a retrieval setting can make answers worse without breaking a
single unit test. For this workload there is a second, stricter risk: a change that lets a user retrieve a
document outside their audience.

## Decision

Every push to `main` runs, in order: lint and unit tests; a Bicep compile; an image build published to
GitHub Container Registry and tagged with the commit; then a release job that

1. signs in to Azure with workload identity federation (GitHub's short-lived token is exchanged for an
   Azure token; no secret is stored in GitHub),
2. runs the 72-question evaluation in-process from the commit's code against the deployed search index,
   Cosmos DB and model,
3. fails the job, and therefore the release, if any threshold in `evals/thresholds.yaml` is missed,
4. only then updates the container app to the image built from the same commit, and
5. checks readiness of the new revision.

Two properties are deliberate:

- **A leak has no threshold.** Any restricted document returned by any retrieval mode, or any restricted
  fact in an answer, fails the gate regardless of the other numbers.
- **The release identity is narrow.** It can read the data plane the evaluation needs and update one
  container app. It cannot create resources or read anything else
  (`infra/modules/github-identity.bicep`).

## Alternatives considered

- **Evaluate after deploying, then roll back on failure.** Users see the regression before the rollback.
- **Evaluate the new revision at zero traffic, then shift traffic.** The stronger design, and what
  Container Apps revisions exist for. It requires obtaining user tokens for test personas inside the
  pipeline; evaluating in-process avoids that and tests the same code. Token validation is covered by unit
  tests instead.
- **A stored client secret for the pipeline.** Rejected: a long-lived credential in a repository's
  settings is exactly what federation removes.

## Consequences

- Each release spends model tokens on the evaluation (about 100,000 input tokens per run at the measured
  1368 per answer).
- The thresholds are starting values from one baseline. They should be reset after several runs, slightly
  below the observed spread, so the gate catches regressions without failing on noise.
- The evaluation set is small and was written alongside the corpus. It guards against regressions; it is
  not a measure of quality on real user questions.
