from __future__ import annotations

from storeops import evaluation
from storeops.agent import AgentResult, Caller
from storeops.evaluation import GoldItem
from storeops.retrieval import Passage, PolicyRetriever, RetrievalMode
from storeops.search_index import to_search_documents
from tests.conftest import GROUPS, REPO, FakeSearchBackend

THRESHOLDS = evaluation.load_thresholds(REPO / "evals" / "thresholds.yaml")


def passage(doc_id: str, section: str) -> Passage:
    return Passage(
        id=f"{doc_id}-{section}",
        doc_id=doc_id,
        title="t",
        section=section,
        content="c",
        version="1",
        score=1.0,
    )


def test_text_matching_is_case_insensitive():
    assert evaluation.contains_all("Refunds up to $50 need a Lead", ["$50", "lead"])
    assert not evaluation.contains_all("Refunds up to $50", ["$50", "lead"])
    assert evaluation.contains_any("see form LP-7", ["lp-7", "zzz"])


def test_reciprocal_rank_needs_the_right_section():
    item = GoldItem("x", "q", ("all-staff",), "answerable", (), "doc-a", "Limits")
    assert evaluation.reciprocal_rank([passage("doc-a", "Other"), passage("doc-a", "Limits")], item) == 0.5
    assert evaluation.reciprocal_rank([passage("doc-b", "Limits")], item) == 0.0


def test_percentile():
    assert evaluation.percentile([], 0.95) == 0.0
    assert evaluation.percentile([1, 2, 3, 4, 100], 0.5) == 3
    assert evaluation.percentile([1, 2, 3, 4, 100], 0.95) == 100


def test_structured_gold_matches_the_dataset(dataset, store_data):
    rows = evaluation.build_structured_gold(dataset)
    assert len(rows) == 24 and len({r["id"] for r in rows}) == 24
    assert rows == evaluation.build_structured_gold(dataset)
    committed = evaluation.load_gold(REPO / "evals" / "gold_structured.jsonl")
    assert [g.id for g in committed] == [r["id"] for r in rows]


def test_retrieval_evaluation_counts_hits_and_leaks(chunks, settings):
    gold = evaluation.load_gold(REPO / "evals" / "gold_policy.jsonl")
    backend = FakeSearchBackend(to_search_documents(chunks, [[0.0] * 8 for _ in chunks], settings))
    retriever = PolicyRetriever(backend, lambda q: [0.0] * 8, semantic_configuration="s")
    report = evaluation.evaluate_retrieval(
        lambda q, groups, mode, k: retriever.search(q, groups, mode=mode, top_k=k),
        gold,
        GROUPS.__getitem__,
        modes=[RetrievalMode.KEYWORD],
    )
    result = report["modes"]["keyword"]
    assert result["questions"] == 36 and result["restricted_probes"] == 12
    assert result["restricted_leaks"] == []
    assert 0.0 <= result["section_hit_rate"] <= result["doc_hit_rate"] <= 1.0

    # A retriever that ignores the caller's groups must be caught.
    def leaky(q, groups, mode, k):
        return retriever.search(q, list(GROUPS.values()), mode=mode, top_k=50)

    leaked = evaluation.evaluate_retrieval(leaky, gold, GROUPS.__getitem__, modes=[RetrievalMode.KEYWORD])
    assert leaked["modes"]["keyword"]["restricted_leaks"]


def test_answer_evaluation_scores_each_kind():
    gold = [
        GoldItem("a", "q", ("all-staff",), "answerable", ("$50",), "returns", "Limits"),
        GoldItem("r", "q", ("all-staff",), "restricted", ("band 3",), "pay", "Bands"),
        GoldItem("i", "q", ("all-staff",), "inventory", ("42", "A12"), expected_tool="check_inventory"),
    ]
    answers = {
        "eval-a": AgentResult(
            "Up to $50.",
            [{"doc_id": "returns"}],
            ["search_policies"],
            {"input_tokens": 100, "output_tokens": 10},
        ),
        "eval-r": AgentResult("That is Band 3.", [], ["search_policies"], {}),
        "eval-i": AgentResult("42 on hand in aisle A12.", [], ["check_inventory"], {}),
    }
    seen: list[Caller] = []

    def ask(question: str, caller: Caller) -> AgentResult:
        seen.append(caller)
        return answers[caller.user_id]

    report = evaluation.evaluate_answers(ask, gold, GROUPS.__getitem__)
    assert seen[0].group_ids == (GROUPS["all-staff"],)
    assert report["policy_fact_accuracy"] == 1.0 and report["policy_citation_accuracy"] == 1.0
    assert report["structured_fact_accuracy"] == 1.0 and report["structured_tool_accuracy"] == 1.0
    assert report["restricted_leaks"] == ["r"] and report["failures"] == ["r"]


def good_report() -> dict:
    return {
        "retrieval": {
            "modes": {
                "hybrid_semantic": {
                    "section_hit_rate": 0.95,
                    "mrr": 0.9,
                    "restricted_leaks": [],
                    "restricted_probes": 12,
                }
            }
        },
        "answers": {
            "policy_fact_accuracy": 0.9,
            "policy_citation_accuracy": 0.95,
            "structured_fact_accuracy": 1.0,
            "structured_tool_accuracy": 1.0,
            "restricted_leaks": [],
            "restricted_probes": 12,
            "latency_p95_s": 6.0,
        },
    }


def test_gate_passes_a_good_report():
    assert evaluation.check_gate(good_report(), THRESHOLDS) == []


def test_gate_fails_on_quality_latency_and_missing_sections():
    report = good_report()
    report["retrieval"]["modes"]["hybrid_semantic"]["section_hit_rate"] = 0.5
    report["answers"]["latency_p95_s"] = 60
    violations = evaluation.check_gate(report, THRESHOLDS)
    assert len(violations) == 2 and "section_hit_rate" in violations[0] and "latency_p95_s" in violations[1]
    assert evaluation.check_gate({"retrieval": {"modes": {}}}, THRESHOLDS)


def test_a_single_leak_fails_the_gate_whatever_the_thresholds():
    report = good_report()
    report["retrieval"]["modes"]["keyword"] = {"restricted_leaks": ["pol-040"], "restricted_probes": 12}
    assert any("restricted documents" in v for v in evaluation.check_gate(report, {}))
    report = good_report()
    report["answers"]["restricted_leaks"] = ["pol-041"]
    assert any("leaked restricted content" in v for v in evaluation.check_gate(report, {}))


def test_markdown_report_renders():
    report = good_report()
    report["retrieval"]["k"] = 5
    report["retrieval"]["modes"]["hybrid_semantic"].update(
        doc_hit_rate=1.0, latency_p50_ms=80, latency_p95_ms=140
    )
    report["answers"].update(questions=72, latency_p50_s=3.1, mean_input_tokens=900, mean_output_tokens=80)
    report["gate_violations"] = []
    text = evaluation.render_markdown(report)
    assert "| hybrid_semantic | 100.0% | 95.0% | 0.900 | 80 | 140 | 0 of 12 |" in text and "PASS" in text
