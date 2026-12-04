# ADR 0001: Identity and document permissions

## Status

Accepted. Implemented in `src/storeops/auth.py`, `src/storeops/retrieval.py`, `src/storeops/search_index.py`
and `src/storeops/agent.py`, covered by unit tests, and run on Azure.

**Measured 2026-12-04:** the 12 restricted-document probes returned zero restricted passages in each of the
four retrieval modes, and the full assistant leaked no restricted document or fact
([baseline report](../results/baseline-2026-12-04.md)). Token validation was exercised with real Microsoft
Entra tokens from the web app, against the orchestrator on Container Apps.

## Context

Staff with different roles ask the same assistant questions. Nine of the fourteen policy documents are
readable by all staff. Five are restricted to store managers, loss prevention or the people team. A
restricted passage must never be scored, returned, or shown to the model on behalf of a caller outside its
audience. A model instruction ("do not reveal HR documents") is not an access control.

## Decision

1. **Callers authenticate with Microsoft Entra ID.** The API accepts a bearer token and checks, in order:
   signature against the tenant's published keys, issuer, audience, expiry, the `Assistant.Ask` scope, and
   the `groups` claim. API Management validates the same token at the edge when it is deployed in front. The API validates
   it again because the container is reachable from inside the network, and a service that trusts a header
   because the gateway checked it fails open when a request is misrouted.
2. **Permissions travel with each passage.** Every passage in the index carries `group_ids`: the Entra
   object IDs of the security groups allowed to read the source document. The field is filterable and not
   retrievable, so the audience of a document cannot be returned to a caller. A document with a missing or
   unknown audience is rejected at load time; it is never defaulted to "everyone".
3. **The search service enforces the filter before ranking.** Every request carries
   `group_ids/any(g: search.in(g, '<caller groups>', ','))`. Vector queries set
   `vector_filter_mode=preFilter`, so the filter applies to the keyword leg and the vector leg before fusion
   and before the semantic ranker.
4. **Fail closed.** A caller with no groups gets an empty result and the service is not called. A token with
   group-claims overage (`_claim_names`) is rejected with 403, because resolving it needs a Microsoft Graph
   call this service has no permission to make. Only groups the application knows are kept from the token.
   Group IDs are checked against the GUID shape before they enter the filter expression.
5. **Identity never passes through the model.** The caller's groups are placed in the LangGraph run
   configuration. The `search_policies` tool exposes one argument, `query`, and reads the groups from
   configuration. The model chooses what to search for. It cannot choose as whom.

## Alternatives considered

- **Native query-time access control in Azure AI Search.** The index declares permission filter fields and
  the query carries the user's token in `x-ms-query-source-authorization`; the service resolves group
  membership itself. The installed SDK exposes `query_source_authorization` on `search()` and
  `permission_filter_option` on the index. It removes the application-built filter, but the token must be
  issued for the search audience, which means an on-behalf-of exchange in the API. It is a candidate to
  adopt once verified on a live service and on the tier in use. Not adopted on documentation alone.
- **One index per audience.** Simple to reason about, but documents shared by two audiences are duplicated,
  a caller in three groups needs three queries merged in application code, and each index is a separate
  thing to operate.
- **Post-filtering in application code.** Restricted passages would be retrieved and then dropped. They
  consume the top-k, so permitted results are lost, and any bug in the filter is a disclosure.

## Consequences

- Permissions are enforced in one place, the service filter, for all four retrieval modes.
- Group membership changes take effect when the user's next token is issued, not immediately. Token
  lifetime bounds the staleness.
- Changing a document's audience requires re-ingesting its passages. Until then the index holds the old
  audience.
- Users in more groups than a token can carry are refused rather than served partially. The fix is
  app-assigned groups on the registration, not a Graph lookup at request time.
- The local `dev` auth mode takes audiences from a header. `create_app` refuses to start in that mode when
  it detects Container Apps, App Service or Kubernetes environment variables.
