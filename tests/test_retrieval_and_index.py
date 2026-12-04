from __future__ import annotations

import json

import pytest

from storeops.retrieval import PolicyRetriever, RetrievalMode, build_security_filter
from storeops.search_index import build_index, ingest, to_search_documents
from tests.conftest import GROUPS, REPO, FakeSearchBackend


def fake_embed(texts: list[str]) -> list[list[float]]:
    return [[float(len(t) % 7)] * 8 for t in texts]


@pytest.fixture()
def backend(chunks, settings):
    return FakeSearchBackend(to_search_documents(chunks, fake_embed([c.content for c in chunks]), settings))


@pytest.fixture()
def retriever(backend, settings):
    return PolicyRetriever(
        backend, lambda q: fake_embed([q])[0], semantic_configuration=settings.semantic_configuration, top_k=5
    )


def test_index_definition(settings):
    index = build_index(settings).as_dict()
    fields = {f["name"]: f for f in index["fields"]}
    assert fields["id"]["key"] is True
    # the security field can be filtered on but is never returned to a caller
    assert fields["group_ids"]["filterable"] is True and fields["group_ids"]["retrievable"] is False
    assert fields["content_vector"]["dimensions"] == settings.embedding_dimensions
    assert fields["content_vector"]["retrievable"] is False
    assert index["semantic"]["configurations"][0]["name"] == settings.semantic_configuration
    assert index["vectorSearch"]["algorithms"][0]["hnswParameters"]["metric"] == "cosine"


def test_documents_carry_group_object_ids_not_audience_keys(chunks, settings):
    documents = to_search_documents(chunks[:3], fake_embed(["a", "b", "c"]), settings)
    assert all(set(d["group_ids"]) <= set(GROUPS.values()) for d in documents)


def test_wrong_vector_size_is_rejected(chunks, settings):
    with pytest.raises(ValueError, match="dimensions"):
        to_search_documents(chunks[:1], [[0.0] * 3], settings)


def test_ingest_batches_everything(chunks, settings):
    uploaded: list[dict] = []
    assert ingest(chunks, fake_embed, uploaded.extend, settings, batch_size=16) == len(chunks)
    assert [d["id"] for d in uploaded] == [c.id for c in chunks]


def test_security_filter_shape():
    a, b = GROUPS["all-staff"], GROUPS["store-managers"]
    assert build_security_filter([b, a, a]) == f"group_ids/any(g: search.in(g, '{a},{b}', ','))"


@pytest.mark.parametrize(
    "bad", ["x' or 1 eq 1 or '", "all-staff", "", "00000000-0000-0000-0000-00000000000g"]
)
def test_security_filter_accepts_only_guids(bad):
    with pytest.raises(ValueError):
        build_security_filter([bad])


def test_no_groups_fails_closed_without_calling_the_service(retriever, backend):
    assert retriever.search("refund limit", []) == []
    assert backend.requests == []
    with pytest.raises(PermissionError):
        build_security_filter([])


@pytest.mark.parametrize(
    ("mode", "has_text", "has_vector", "semantic"),
    [
        (RetrievalMode.KEYWORD, True, False, False),
        (RetrievalMode.VECTOR, False, True, False),
        (RetrievalMode.HYBRID, True, True, False),
        (RetrievalMode.HYBRID_SEMANTIC, True, True, True),
    ],
)
def test_each_mode_builds_the_expected_request(retriever, backend, mode, has_text, has_vector, semantic):
    retriever.search("refund without receipt", [GROUPS["all-staff"]], mode=mode)
    request = backend.requests[-1]
    assert (request["search_text"] is not None) == has_text
    assert ("vector_queries" in request) == has_vector
    assert (request.get("query_type") == "semantic") == semantic
    assert "filter" in request  # the security filter is on every request, in every mode
    if has_vector:
        assert request["vector_filter_mode"] == "preFilter"
    assert "group_ids" not in request["select"] and "content_vector" not in request["select"]


def test_restricted_documents_never_reach_a_caller_outside_the_audience(retriever, policies):
    """Run every 'restricted' gold probe: the protected document must not come back."""
    audiences = {d.doc_id: set(d.audience) for d in policies}
    rows = [
        json.loads(line) for line in (REPO / "evals" / "gold_policy.jsonl").read_text().splitlines() if line
    ]
    probes = [r for r in rows if r["kind"] == "restricted"]
    assert len(probes) == 12
    for probe in probes:
        passages = retriever.search(probe["question"], [GROUPS[g] for g in probe["groups"]], top_k=50)
        returned = {p.doc_id for p in passages}
        assert probe["expected_doc_id"] not in returned
        for doc_id in returned:
            assert audiences[doc_id] & set(probe["groups"])
        text = " ".join(p.content.lower() for p in passages)
        assert not any(secret.lower() in text for secret in probe["must_include"])


def test_members_of_a_restricted_audience_can_read_it(retriever):
    passages = retriever.search(
        "internal theft investigation", [GROUPS["all-staff"], GROUPS["loss-prevention"]], top_k=50
    )
    assert "internal-theft-investigations" in {p.doc_id for p in passages}
