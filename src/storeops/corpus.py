"""The synthetic Larkfield Markets data set.

Two halves:

* policy documents - hand-written Markdown in ``data/policies`` with YAML front matter that names the
  audiences allowed to read each document;
* structured data - stores, inventory positions and promotions, generated deterministically from a fixed
  seed so that evaluation questions have stable answers.

Nothing here comes from a real retailer.
"""

from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

import yaml

from storeops.config import GROUP_KEYS

SEED = 20261207
# All generated dates hang off this anchor (a Monday) so the data set never drifts with the clock.
ANCHOR = date(2026, 12, 7)

STORES = [
    ("LM-101", "Larkfield Downtown", "Sacramento, CA"),
    ("LM-102", "Larkfield Riverbend", "Sacramento, CA"),
    ("LM-103", "Larkfield Oak Park", "Elk Grove, CA"),
    ("LM-104", "Larkfield Harbor", "Stockton, CA"),
    ("LM-105", "Larkfield Foothill", "Roseville, CA"),
    ("LM-106", "Larkfield Valley", "Modesto, CA"),
]

# (department, aisle, [(name, brand, pack, unit_price)])
CATALOG: list[tuple[str, str, list[tuple[str, str, str, float]]]] = [
    (
        "Dairy",
        "A12",
        [
            ("Whole Milk", "Larkfield Select", "1 gal", 4.29),
            ("Oat Milk Original", "Plainsong", "64 fl oz", 4.99),
            ("Greek Yogurt Plain", "Halden", "32 oz", 5.49),
            ("Large Eggs Grade A", "Larkfield Select", "12 ct", 3.79),
            ("Unsalted Butter", "Halden", "1 lb", 5.29),
            ("Shredded Cheddar", "Larkfield Select", "8 oz", 3.49),
        ],
    ),
    (
        "Produce",
        "P01",
        [
            ("Bananas", "Loose", "per lb", 0.69),
            ("Hass Avocados", "Loose", "each", 1.49),
            ("Baby Spinach", "Greenrow", "5 oz", 3.29),
            ("Honeycrisp Apples", "Loose", "per lb", 2.99),
            ("Roma Tomatoes", "Loose", "per lb", 1.79),
            ("Yellow Onions", "Loose", "3 lb bag", 3.19),
        ],
    ),
    (
        "Bakery",
        "B03",
        [
            ("Sourdough Loaf", "Larkfield Bakehouse", "24 oz", 5.99),
            ("Whole Wheat Sandwich Bread", "Miller Row", "20 oz", 3.99),
            ("Butter Croissants", "Larkfield Bakehouse", "4 ct", 4.99),
            ("Flour Tortillas", "Casa Verano", "10 ct", 3.49),
        ],
    ),
    (
        "Meat & Seafood",
        "M07",
        [
            ("Chicken Breast Boneless", "Larkfield Select", "per lb", 4.99),
            ("Ground Beef 85/15", "Larkfield Select", "1 lb", 6.49),
            ("Atlantic Salmon Fillet", "Northline", "per lb", 11.99),
            ("Thick Cut Bacon", "Brandt & Sons", "16 oz", 7.99),
        ],
    ),
    (
        "Frozen",
        "F21",
        [
            ("Frozen Peas", "Greenrow", "16 oz", 2.29),
            ("Margherita Pizza", "Forno Nove", "14 oz", 6.99),
            ("Vanilla Ice Cream", "Halden", "1.5 qt", 5.99),
            ("Frozen Blueberries", "Greenrow", "12 oz", 4.49),
        ],
    ),
    (
        "Pantry",
        "G15",
        [
            ("Extra Virgin Olive Oil", "Casa Verano", "500 ml", 9.99),
            ("Basmati Rice", "Kestrel", "2 lb", 4.79),
            ("Black Beans", "Larkfield Select", "15 oz", 1.19),
            ("Peanut Butter Creamy", "Miller Row", "16 oz", 3.89),
            ("Spaghetti", "Forno Nove", "16 oz", 1.99),
            ("Marinara Sauce", "Forno Nove", "24 oz", 3.99),
            ("Rolled Oats", "Kestrel", "42 oz", 5.49),
        ],
    ),
    (
        "Beverages",
        "G18",
        [
            ("Sparkling Water Lime", "Plainsong", "12 pk", 5.99),
            ("Cold Brew Coffee", "Northline", "48 fl oz", 6.49),
            ("Orange Juice No Pulp", "Larkfield Select", "52 fl oz", 4.49),
        ],
    ),
    (
        "Baby",
        "H04",
        [
            ("Infant Formula Stage 1", "Tendril", "20.5 oz", 32.99),
            ("Baby Wipes Unscented", "Tendril", "216 ct", 8.99),
            ("Diapers Size 3", "Tendril", "84 ct", 27.99),
        ],
    ),
    (
        "Household",
        "H09",
        [
            ("Dish Soap", "Clearwell", "24 fl oz", 3.69),
            ("Paper Towels", "Clearwell", "6 rolls", 9.49),
            ("Laundry Detergent", "Clearwell", "92 fl oz", 13.99),
        ],
    ),
]

PROMO_TYPES = [
    ("percent_off", "{value}% off"),
    ("price_point", "Sale price ${value:.2f}"),
    ("bogo", "Buy one get one free"),
    ("multi_buy", "2 for ${value:.2f}"),
]


@dataclass(frozen=True)
class PolicyDocument:
    doc_id: str
    title: str
    audience: tuple[str, ...]
    owner: str
    version: str
    effective_date: str
    body: str
    path: str = field(compare=False, default="")


def _split_front_matter(text: str, path: Path) -> tuple[dict, str]:
    if not text.startswith("---"):
        raise ValueError(f"{path}: missing YAML front matter")
    _, raw_meta, body = text.split("---", 2)
    meta = yaml.safe_load(raw_meta) or {}
    return meta, body.strip()


def load_policies(policy_dir: Path) -> list[PolicyDocument]:
    """Read every policy document, validating the access-control metadata on the way in.

    A document with a missing or unknown audience is a hard error: silently indexing it would either hide
    it from everyone or, worse, default it to everyone.
    """
    documents = []
    for path in sorted(policy_dir.glob("*.md")):
        meta, body = _split_front_matter(path.read_text(encoding="utf-8"), path)
        audience = tuple(meta.get("audience") or ())
        if not audience:
            raise ValueError(f"{path}: 'audience' is required and cannot be empty")
        unknown = [a for a in audience if a not in GROUP_KEYS]
        if unknown:
            raise ValueError(f"{path}: unknown audience {unknown}; expected a subset of {GROUP_KEYS}")
        if meta.get("doc_id") != path.stem:
            raise ValueError(f"{path}: doc_id must equal the file name")
        documents.append(
            PolicyDocument(
                doc_id=meta["doc_id"],
                title=str(meta["title"]),
                audience=audience,
                owner=str(meta.get("owner", "")),
                version=str(meta.get("version", "")),
                effective_date=str(meta.get("effective_date", "")),
                body=body,
                path=str(path),
            )
        )
    if not documents:
        raise ValueError(f"No policy documents found in {policy_dir}")
    return documents


@dataclass(frozen=True)
class InventoryPosition:
    id: str  # Cosmos item id: the SKU (unique inside a store partition)
    store_id: str
    sku: str
    name: str
    brand: str
    department: str
    aisle: str
    pack: str
    unit_price: float
    on_hand: int
    on_order: int
    reorder_point: int
    next_delivery: str | None
    last_counted: str


@dataclass(frozen=True)
class Promotion:
    id: str
    store_id: str
    promo_id: str
    sku: str
    name: str
    department: str
    offer: str
    promo_type: str
    regular_price: float
    start_date: str
    end_date: str
    signage: str


@dataclass(frozen=True)
class Dataset:
    stores: list[dict]
    inventory: list[InventoryPosition]
    promotions: list[Promotion]

    def to_json(self) -> dict:
        return {
            "anchor_date": ANCHOR.isoformat(),
            "stores": self.stores,
            "inventory": [asdict(i) for i in self.inventory],
            "promotions": [asdict(p) for p in self.promotions],
        }


def generate_dataset(seed: int = SEED) -> Dataset:
    """Deterministic stores, inventory and promotions. Same seed, same bytes."""
    rng = random.Random(seed)
    stores = [{"store_id": sid, "name": name, "city": city} for sid, name, city in STORES]

    products = []
    counter = 1000
    for department, aisle, items in CATALOG:
        for name, brand, pack, price in items:
            counter += 7
            products.append(
                {
                    "sku": f"SKU-{counter}",
                    "name": name,
                    "brand": brand,
                    "department": department,
                    "aisle": aisle,
                    "pack": pack,
                    "unit_price": price,
                }
            )

    inventory: list[InventoryPosition] = []
    for store in stores:
        for product in products:
            reorder_point = rng.choice([12, 18, 24, 36, 48])
            roll = rng.random()
            if roll < 0.08:
                on_hand = 0  # out of stock
            elif roll < 0.25:
                on_hand = rng.randint(1, reorder_point - 1)  # below reorder point
            else:
                on_hand = rng.randint(reorder_point, reorder_point * 5)
            on_order = rng.choice([0, 24, 48, 72]) if on_hand < reorder_point else rng.choice([0, 0, 24])
            next_delivery = (ANCHOR + timedelta(days=rng.randint(1, 5))).isoformat() if on_order else None
            inventory.append(
                InventoryPosition(
                    id=product["sku"],
                    store_id=store["store_id"],
                    sku=product["sku"],
                    name=product["name"],
                    brand=product["brand"],
                    department=product["department"],
                    aisle=product["aisle"],
                    pack=product["pack"],
                    unit_price=product["unit_price"],
                    on_hand=on_hand,
                    on_order=on_order,
                    reorder_point=reorder_point,
                    next_delivery=next_delivery,
                    last_counted=(ANCHOR - timedelta(days=rng.randint(0, 6))).isoformat(),
                )
            )

    promotions: list[Promotion] = []
    promo_number = 4100
    for product in rng.sample(products, 14):
        promo_number += 1
        promo_type, template = rng.choice(PROMO_TYPES)
        price = product["unit_price"]
        if promo_type == "percent_off":
            value = rng.choice([10, 15, 20, 25, 30])
        elif promo_type == "price_point":
            value = round(price * rng.choice([0.7, 0.75, 0.8]), 2)
        elif promo_type == "multi_buy":
            value = round(price * 2 * rng.choice([0.75, 0.8, 0.85]), 2)
        else:
            value = 0
        start = ANCHOR + timedelta(days=rng.choice([-3, 0, 2, 4, 7]))
        end = start + timedelta(days=rng.choice([6, 6, 13]))
        participating = rng.sample(stores, rng.choice([2, 3, 6]))
        for store in sorted(participating, key=lambda s: s["store_id"]):
            promotions.append(
                Promotion(
                    id=f"PR-{promo_number}",
                    store_id=store["store_id"],
                    promo_id=f"PR-{promo_number}",
                    sku=product["sku"],
                    name=product["name"],
                    department=product["department"],
                    offer=template.format(value=value),
                    promo_type=promo_type,
                    regular_price=price,
                    start_date=start.isoformat(),
                    end_date=end.isoformat(),
                    signage=rng.choice(["shelf tag", "shelf tag + endcap", "shelf tag + front lobby"]),
                )
            )
    return Dataset(stores=stores, inventory=inventory, promotions=promotions)


def write_dataset(path: Path, seed: int = SEED) -> Dataset:
    dataset = generate_dataset(seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dataset.to_json(), indent=2) + "\n", encoding="utf-8")
    return dataset


def read_dataset(path: Path) -> Dataset:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return Dataset(
        stores=raw["stores"],
        inventory=[InventoryPosition(**i) for i in raw["inventory"]],
        promotions=[Promotion(**p) for p in raw["promotions"]],
    )
