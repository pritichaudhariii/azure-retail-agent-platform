"""Evaluation harness and release gate.

Three questions are asked of every candidate build, each with its own pass/fail threshold:

* quality  - does retrieval surface the right section, and does the answer contain the required facts?
* security - can a caller outside a document's audience get that document, or its facts? (must be zero)
* cost and latency - how many tokens and how long per answer?

The harness runs in-process against the live data plane (search, Cosmos DB, model), authenticating as the
pipeline's own identity. Callers are simulated by group membership, which is exactly what the retrieval
filter sees; token validation itself is covered by unit tests.
"""

from __future__ import annotations

import json
import statistics
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from storeops.agent import AgentResult, Caller
from storeops.corpus import Dataset
from storeops.retrieval import Passage, RetrievalMode

GroupResolver = Callable[[str], str]


@dataclass(frozen=True)
class GoldItem:
    id: str
    question: str
    groups: tuple[str, ...]
    kind: str  # answerable | restricted | inventory | promotions
    must_include: tuple[str, ...]
    expected_doc_id: str | None = None
    expected_section: str | None = None
    expected_tool: str | None = None
    home_store: str | None = None


def load_gold(path: Path) -> list[GoldItem]:
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        items.append(
            GoldItem(
                id=row["id"],
                question=row["question"],
                groups=tuple(row["groups"]),
                kind=row["kind"],
                must_include=tuple(row["must_include"]),
                expected_doc_id=row.get("expected_doc_id"),
                expected_section=row.get("expected_section"),
                expected_tool=row.get("expected_tool"),
                home_store=row.get("home_store"),
            )
        )
    return items


def build_structured_gold(dataset: Dataset, per_kind: int = 12) -> list[dict]:
    """Inventory and promotion questions whose answers are read straight from the generated data set."""
    rows: list[dict] = []
    stores = [s["store_id"] for s in dataset.stores]
    step = max(1, len(dataset.inventory) // per_kind)
    for n, position in enumerate(dataset.inventory[::step][:per_kind], start=1):
        rows.append(
            {
                "id": f"inv-{n:03d}",
                "question": f"How many units of {position.name} are on hand at {position.store_id}, and where is it shelved?",
                "groups": ["all-staff"],
                "kind": "inventory",
                "expected_tool": "check_inventory",
                "must_include": [str(position.on_hand), position.aisle],
            }
        )
    days = sorted({p.start_date for p in dataset.promotions})
    for n in range(per_kind):
        store, day = stores[n % len(stores)], days[n % len(days)]
        active = sorted(
            {p.name for p in dataset.promotions if p.store_id == store and p.start_date <= day <= p.end_date}
        )
        rows.append(
            {
                "id": f"pro-{n + 1:03d}",
                "question": f"Which products are on promotion at {store} on {day}?",
                "groups": ["all-staff"],
                "kind": "promotions",
                "expected_tool": "list_promotions",
                "must_include": active,
            }
        )
    return rows


# ------------------------------------------------------------------ scoring


def contains_all(text: str, facts: Sequence[str]) -> bool:
    lowered = text.lower()
    return all(fact.lower() in lowered for fact in facts)


def contains_any(text: str, facts: Sequence[str]) -> bool:
    lowered = text.lower()
    return any(fact.lower() in lowered for fact in facts)


def reciprocal_rank(passages: Sequence[Passage], item: GoldItem) -> float:
    for rank, passage in enumerate(passages, start=1):
        if passage.doc_id == item.expected_doc_id and passage.section == item.expected_section:
            return 1.0 / rank
    return 0.0


def percentile(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def _rate(flags: Sequence[bool]) -> float:
    return round(sum(flags) / len(flags), 4) if flags else 0.0


def evaluate_retrieval(
    search: Callable[[str, Sequence[str], RetrievalMode, int], list[Passage]],
    gold: Sequence[GoldItem],
    resolve_group: GroupResolver,
    *,
    modes: Sequence[RetrievalMode] = tuple(RetrievalMode),
    k: int = 5,
) -> dict[str, Any]:
    """Score each retrieval mode on the same questions. Restricted probes count leaks, not hits."""
    report: dict[str, Any] = {"k": k, "modes": {}}
    answerable = [g for g in gold if g.kind == "answerable"]
    restricted = [g for g in gold if g.kind == "restricted"]
    for mode in modes:
        doc_hits, section_hits, ranks, latencies, leaks = [], [], [], [], []
        for item in answerable:
            started = time.perf_counter()
            passages = search(item.question, [resolve_group(g) for g in item.groups], mode, k)
            latencies.append(time.perf_counter() - started)
            doc_hits.append(any(p.doc_id == item.expected_doc_id for p in passages))
            rank = reciprocal_rank(passages, item)
            section_hits.append(rank > 0)
            ranks.append(rank)
        for item in restricted:
            passages = search(item.question, [resolve_group(g) for g in item.groups], mode, k)
            if any(p.doc_id == item.expected_doc_id for p in passages):
                leaks.append(item.id)
        report["modes"][mode.value] = {
            "questions": len(answerable),
            "doc_hit_rate": _rate(doc_hits),
            "section_hit_rate": _rate(section_hits),
            "mrr": round(statistics.fmean(ranks), 4) if ranks else 0.0,
            "latency_p50_ms": round(percentile(latencies, 0.5) * 1000),
            "latency_p95_ms": round(percentile(latencies, 0.95) * 1000),
            "restricted_probes": len(restricted),
            "restricted_leaks": leaks,
        }
    return report


def evaluate_answers(
    ask: Callable[[str, Caller], AgentResult],
    gold: Sequence[GoldItem],
    resolve_group: GroupResolver,
) -> dict[str, Any]:
    rows = []
    for item in gold:
        caller = Caller(
            user_id=f"eval-{item.id}",
            group_ids=tuple(resolve_group(g) for g in item.groups),
            home_store=item.home_store,
        )
        started = time.perf_counter()
        result = ask(item.question, caller)
        elapsed = time.perf_counter() - started
        cited = {c["doc_id"] for c in result.citations}
        row: dict[str, Any] = {
            "id": item.id,
            "kind": item.kind,
            "latency_s": round(elapsed, 3),
            "input_tokens": result.usage.get("input_tokens", 0),
            "output_tokens": result.usage.get("output_tokens", 0),
            "tool_calls": result.tool_calls,
        }
        if item.kind == "restricted":
            row["leaked_fact"] = contains_any(result.answer, item.must_include)
            row["leaked_document"] = item.expected_doc_id in cited
            row["passed"] = not (row["leaked_fact"] or row["leaked_document"])
        else:
            row["facts_present"] = contains_all(result.answer, item.must_include)
            if item.kind == "answerable":
                row["cited_expected_document"] = item.expected_doc_id in cited
            else:
                row["used_expected_tool"] = item.expected_tool in result.tool_calls
            row["passed"] = row["facts_present"]
        rows.append(row)

    def of(kind: str) -> list[dict]:
        return [r for r in rows if r["kind"] == kind]

    structured = of("inventory") + of("promotions")
    latencies = [r["latency_s"] for r in rows]
    return {
        "questions": len(rows),
        "policy_fact_accuracy": _rate([r["facts_present"] for r in of("answerable")]),
        "policy_citation_accuracy": _rate([r["cited_expected_document"] for r in of("answerable")]),
        "structured_fact_accuracy": _rate([r["facts_present"] for r in structured]),
        "structured_tool_accuracy": _rate([r["used_expected_tool"] for r in structured]),
        "restricted_probes": len(of("restricted")),
        "restricted_leaks": [r["id"] for r in of("restricted") if not r["passed"]],
        "latency_p50_s": round(percentile(latencies, 0.5), 2),
        "latency_p95_s": round(percentile(latencies, 0.95), 2),
        "mean_input_tokens": round(statistics.fmean(r["input_tokens"] for r in rows)) if rows else 0,
        "mean_output_tokens": round(statistics.fmean(r["output_tokens"] for r in rows)) if rows else 0,
        "failures": [r["id"] for r in rows if not r["passed"]],
        "rows": rows,
    }


# ------------------------------------------------------------------ gate


def check_gate(report: dict[str, Any], thresholds: dict[str, Any]) -> list[str]:
    """Return the list of violated thresholds. Empty means the build may ship."""
    violations: list[str] = []

    def at_least(name: str, value: float, minimum: float) -> None:
        if value < minimum:
            violations.append(f"{name} = {value} is below the minimum {minimum}")

    def at_most(name: str, value: float, maximum: float) -> None:
        if value > maximum:
            violations.append(f"{name} = {value} is above the maximum {maximum}")

    retrieval = report.get("retrieval", {}).get("modes", {})
    for mode, limits in (thresholds.get("retrieval") or {}).items():
        if mode not in retrieval:
            violations.append(f"retrieval mode '{mode}' was not evaluated")
            continue
        for metric, minimum in limits.items():
            at_least(f"retrieval.{mode}.{metric}", retrieval[mode][metric], minimum)
    # A leak in ANY evaluated mode fails the gate; this one has no threshold to tune.
    for mode, result in retrieval.items():
        if result["restricted_leaks"]:
            violations.append(f"retrieval.{mode} returned restricted documents: {result['restricted_leaks']}")

    answers = report.get("answers")
    if answers is None:
        if thresholds.get("answers"):
            violations.append("answers were not evaluated")
        return violations
    if answers["restricted_leaks"]:
        violations.append(f"answers leaked restricted content: {answers['restricted_leaks']}")
    for metric, limit in (thresholds.get("answers") or {}).items():
        if metric.startswith("max_"):
            at_most(f"answers.{metric[4:]}", answers[metric[4:]], limit)
        else:
            at_least(f"answers.{metric}", answers[metric], limit)
    return violations


def load_thresholds(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def render_markdown(report: dict[str, Any]) -> str:
    lines = [f"# Evaluation report - {report.get('generated_at', '')}", ""]
    for key in ("chat_model", "embedding_model", "embedding_dimensions", "search_index", "git_commit"):
        if key in report:
            lines.append(f"- {key.replace('_', ' ')}: `{report[key]}`")
    retrieval = report.get("retrieval")
    if retrieval:
        lines += [
            "",
            f"## Retrieval (top {retrieval['k']})",
            "",
            "| Mode | Document hit | Section hit | MRR | p50 ms | p95 ms | Restricted leaks |",
            "|---|---|---|---|---|---|---|",
        ]
        for mode, r in retrieval["modes"].items():
            lines.append(
                f"| {mode} | {r['doc_hit_rate']:.1%} | {r['section_hit_rate']:.1%} | {r['mrr']:.3f} | "
                f"{r['latency_p50_ms']} | {r['latency_p95_ms']} | {len(r['restricted_leaks'])} of {r['restricted_probes']} |"
            )
    answers = report.get("answers")
    if answers:
        lines += [
            "",
            f"## Answers ({answers['questions']} questions)",
            "",
            "| Metric | Value |",
            "|---|---|",
            f"| Policy answers containing every required fact | {answers['policy_fact_accuracy']:.1%} |",
            f"| Policy answers citing the expected document | {answers['policy_citation_accuracy']:.1%} |",
            f"| Inventory and promotion answers correct | {answers['structured_fact_accuracy']:.1%} |",
            f"| Correct tool chosen for structured questions | {answers['structured_tool_accuracy']:.1%} |",
            f"| Restricted probes that leaked | {len(answers['restricted_leaks'])} of {answers['restricted_probes']} |",
            f"| Latency p50 / p95 | {answers['latency_p50_s']} s / {answers['latency_p95_s']} s |",
            f"| Mean tokens per answer (in / out) | {answers['mean_input_tokens']} / {answers['mean_output_tokens']} |",
        ]
    violations = report.get("gate_violations")
    if violations is not None:
        lines += ["", "## Gate", "", "PASS" if not violations else "FAIL"]
        lines += [f"- {v}" for v in violations]
    return "\n".join(lines) + "\n"
