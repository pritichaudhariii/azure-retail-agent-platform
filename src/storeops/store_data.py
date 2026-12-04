"""Inventory and promotion lookups.

Structured questions ("how many are on hand?") are answered from the operational store, not from the
search index. In Azure this is Cosmos DB for NoSQL with ``store_id`` as the partition key, so every lookup
an associate makes is a single-partition query. The in-memory implementation serves tests and local runs
and is the specification the Cosmos implementation has to match.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from typing import Any, Protocol

from storeops.corpus import Dataset

MAX_ROWS = 20


class StoreData(Protocol):
    def find_inventory(self, store_id: str, product: str) -> list[dict]: ...

    def promotions_on(self, store_id: str, on: date, department: str | None = None) -> list[dict]: ...

    def store_ids(self) -> list[str]: ...


def _public(item: dict) -> dict:
    """Drop Cosmos system properties and the synthetic id."""
    return {k: v for k, v in item.items() if not k.startswith("_") and k != "id"}


class InMemoryStoreData:
    def __init__(self, dataset: Dataset) -> None:
        self._inventory = [asdict(i) for i in dataset.inventory]
        self._promotions = [asdict(p) for p in dataset.promotions]
        self._stores = [s["store_id"] for s in dataset.stores]

    def store_ids(self) -> list[str]:
        return list(self._stores)

    def find_inventory(self, store_id: str, product: str) -> list[dict]:
        needle = product.strip().lower()
        if not needle:
            return []
        rows = [
            _public(i)
            for i in self._inventory
            if i["store_id"] == store_id and (i["sku"].lower() == needle or needle in i["name"].lower())
        ]
        return sorted(rows, key=lambda r: r["name"])[:MAX_ROWS]

    def promotions_on(self, store_id: str, on: date, department: str | None = None) -> list[dict]:
        day = on.isoformat()
        rows = [
            _public(p)
            for p in self._promotions
            if p["store_id"] == store_id
            and p["start_date"] <= day <= p["end_date"]
            and (department is None or p["department"].lower() == department.strip().lower())
        ]
        return sorted(rows, key=lambda r: r["promo_id"])[:MAX_ROWS]


class CosmosStoreData:
    """Cosmos DB implementation. Queries are parameterised and always scoped to one partition."""

    def __init__(self, database: Any, store_ids: list[str]) -> None:
        self._inventory = database.get_container_client("inventory")
        self._promotions = database.get_container_client("promotions")
        self._stores = store_ids

    def store_ids(self) -> list[str]:
        return list(self._stores)

    def find_inventory(self, store_id: str, product: str) -> list[dict]:
        needle = product.strip().lower()
        if not needle:
            return []
        items = self._inventory.query_items(
            query=(
                f"SELECT TOP {MAX_ROWS} * FROM c WHERE LOWER(c.sku) = @p OR CONTAINS(LOWER(c.name), @p) "
                "ORDER BY c.name"
            ),
            parameters=[{"name": "@p", "value": needle}],
            partition_key=store_id,
        )
        return [_public(i) for i in items]

    def promotions_on(self, store_id: str, on: date, department: str | None = None) -> list[dict]:
        query = f"SELECT TOP {MAX_ROWS} * FROM c WHERE c.start_date <= @d AND c.end_date >= @d"
        parameters: list[dict[str, Any]] = [{"name": "@d", "value": on.isoformat()}]
        if department:
            query += " AND LOWER(c.department) = @dept"
            parameters.append({"name": "@dept", "value": department.strip().lower()})
        items = self._promotions.query_items(
            query=query + " ORDER BY c.promo_id", parameters=parameters, partition_key=store_id
        )
        return [_public(i) for i in items]
