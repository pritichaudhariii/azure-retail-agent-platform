from __future__ import annotations

import json
from datetime import date

import pytest

from storeops.chunking import chunk_document, count_tokens, split_sections, window_tokens
from storeops.config import GROUP_KEYS
from storeops.corpus import ANCHOR, PolicyDocument, generate_dataset, load_policies
from tests.conftest import REPO


def test_policy_corpus_loads_with_valid_audiences(policies):
    assert len(policies) == 14
    for document in policies:
        assert document.audience and set(document.audience) <= set(GROUP_KEYS)
    restricted = [d for d in policies if "all-staff" not in d.audience]
    assert len(restricted) == 5


def test_document_without_audience_is_rejected(tmp_path):
    (tmp_path / "x.md").write_text("---\ndoc_id: x\ntitle: X\n---\n# X\n## A\ntext\n")
    with pytest.raises(ValueError, match="audience"):
        load_policies(tmp_path)


def test_document_with_unknown_audience_is_rejected(tmp_path):
    (tmp_path / "x.md").write_text("---\ndoc_id: x\ntitle: X\naudience: [everyone]\n---\n# X\n## A\ntext\n")
    with pytest.raises(ValueError, match="unknown audience"):
        load_policies(tmp_path)


def test_sections_follow_headings():
    body = "# Title\n\nIntro line.\n\n## First\nalpha\n\n## Second\nbeta\n"
    assert split_sections(body) == [("Overview", "Intro line."), ("First", "alpha"), ("Second", "beta")]


def test_long_sections_are_windowed_with_overlap():
    text = " ".join(f"word{i}" for i in range(600))
    windows = window_tokens(text, chunk_tokens=200, overlap_tokens=40)
    assert len(windows) > 1
    assert all(count_tokens(w) <= 200 for w in windows)
    # consecutive windows share text
    assert windows[0].split()[-5:] == [w for w in windows[1].split() if w in windows[0].split()[-5:]][-5:]
    # nothing is lost
    assert {f"word{i}" for i in range(600)} <= set(" ".join(windows).split())


def test_window_arguments_are_validated():
    with pytest.raises(ValueError):
        window_tokens("x", chunk_tokens=10, overlap_tokens=10)


def test_chunks_inherit_document_permissions_and_unique_ids(policies, chunks):
    assert len({c.id for c in chunks}) == len(chunks)
    by_doc = {d.doc_id: d for d in policies}
    for chunk in chunks:
        assert chunk.audience == by_doc[chunk.doc_id].audience
        assert count_tokens(chunk.content) <= 400


def test_chunk_keys_are_valid_search_keys():
    document = PolicyDocument("a.b c", "T", ("all-staff",), "o", "1", "2026-01-01", "## S\ntext")
    assert chunk_document(document)[0].id == "a-b-c-000"


def test_dataset_is_deterministic(dataset):
    assert generate_dataset().to_json() == dataset.to_json()
    assert len(dataset.stores) == 6
    assert len(dataset.inventory) == 6 * 40
    assert any(i.on_hand == 0 for i in dataset.inventory)
    for promotion in dataset.promotions:
        assert date.fromisoformat(promotion.start_date) <= date.fromisoformat(promotion.end_date)
        assert abs((date.fromisoformat(promotion.start_date) - ANCHOR).days) <= 7


def test_gold_policy_questions_are_consistent_with_the_corpus(policies):
    by_doc = {d.doc_id: d for d in policies}
    rows = [
        json.loads(line) for line in (REPO / "evals" / "gold_policy.jsonl").read_text().splitlines() if line
    ]
    assert len(rows) == 48
    for row in rows:
        document = by_doc[row["expected_doc_id"]]
        sections = dict(split_sections(document.body))
        assert row["expected_section"] in sections, row["id"]
        allowed = bool(set(row["groups"]) & set(document.audience))
        assert allowed == (row["kind"] == "answerable"), row["id"]
        for fact in row["must_include"]:
            assert fact.lower() in sections[row["expected_section"]].lower(), (row["id"], fact)
