# ADR 0004: Operational data store

## Status

Accepted for this workload. The query logic is implemented twice in `src/storeops/store_data.py`: an
in-memory version used by tests, and a Cosmos DB version that runs against the deployed account
(`infra/modules/data.bicep`: free tier, key authentication disabled).

**Measured 2026-12-04:** all 24 inventory and promotion evaluation questions were answered correctly from
Cosmos DB. In one traced request the stock lookup took 22 ms as a single-partition query
([trace](../results/trace-2026-12-04.md)). Request charge (RU) per lookup has not been recorded.

## Context

The assistant needs two lookups: stock for a product at one store, and promotions active at one store on a
date. The data set is small (6 stores, 240 inventory positions, 62 store promotions) and synthetic. Every
question an associate asks is about one store. The project also has a constraint: no keys or connection
strings anywhere, and no monthly cost for a store that is idle most of the time.

## Decision

Azure Cosmos DB for NoSQL, with:

- **Database** `storeops`, **containers** `inventory` and `promotions`.
- **Partition key** `/store_id` on both. The item `id` is the SKU in `inventory` and the promotion ID in
  `promotions`, each unique within a store.
- **Queries** are parameterized and pass `partition_key=store_id`, so each lookup reads one logical
  partition. Results are capped at 20 rows.
- **Authentication** with Microsoft Entra ID through `DefaultAzureCredential`: managed identity in Azure,
  the developer's `az login` locally. Key-based access is disabled on the account.
- **Free tier** on the account, which covers this volume.

`store_id` is the partition key because it is present in every query, it spreads data evenly across stores,
and it matches how the business thinks about the data.

## Alternatives considered

- **Azure SQL Database.** For a real retailer this is often the better answer. Inventory in production
  joins to products, suppliers, orders and price history; reporting needs aggregates across stores; and the
  existing retail systems are usually relational already. If the assistant had to answer "which stores are
  below reorder point for dairy" or reconcile against a point-of-sale system, SQL would be chosen and this
  record replaced. Cosmos DB was chosen here because the access pattern is two partition-scoped lookups
  with no joins, the Python SDK needs no database driver in the container image, and data-plane access
  control with Entra ID needs no secret.
- **Keep structured data in the search index.** One fewer service. But a search index returns the most
  similar rows, not the exact row, has no notion of a partition-scoped read, and would be re-indexed on
  every stock change. Stock counts change constantly; policy text does not.
- **Files in Blob Storage loaded into memory.** Enough for a demo, and it would not show a data-plane
  identity model or a partitioning decision.

## Consequences

- Both lookups are single-partition and cheap. A cross-store question would be a cross-partition query;
  the tools do not offer one (ADR 0003).
- The product-name match uses `CONTAINS(LOWER(c.name), @p)`. That is a scan within one partition, which is
  acceptable at 40 items per store and would need a different approach (a search index over the product
  catalog) at real catalog size.
- The in-memory implementation is the specification. If the two diverge, the Cosmos DB version is wrong.
- Only one free-tier Cosmos DB account is allowed per subscription. A second environment in the same
  subscription would be billed.
- Moving to Azure SQL later changes one class behind the `StoreData` protocol. The agent and its tools do
  not change.
