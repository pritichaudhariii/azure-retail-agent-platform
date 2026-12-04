from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from storeops.chunking import chunk_document
from storeops.config import GROUP_KEYS, Settings
from storeops.corpus import generate_dataset, load_policies
from storeops.store_data import InMemoryStoreData

REPO = Path(__file__).resolve().parents[1]
GROUPS = {key: f"00000000-0000-0000-0000-00000000000{n}" for n, key in enumerate(GROUP_KEYS, start=1)}


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(
        _env_file=None,
        auth_mode="dev",
        group_ids=GROUPS,
        embedding_dimensions=8,
        tenant_id="11111111-1111-1111-1111-111111111111",
        api_audience="api://storeops-test",
    )


@pytest.fixture(scope="session")
def policies():
    return load_policies(REPO / "data" / "policies")


@pytest.fixture(scope="session")
def chunks(policies, settings):
    return [
        c for d in policies for c in chunk_document(d, settings.chunk_tokens, settings.chunk_overlap_tokens)
    ]


@pytest.fixture(scope="session")
def dataset():
    return generate_dataset()


@pytest.fixture()
def store_data(dataset):
    return InMemoryStoreData(dataset)


class FakeSearchBackend:
    """Stands in for Azure AI Search in unit tests.

    It honours the one behaviour the tests rely on - the ``group_ids`` security filter - by parsing the
    filter the retriever built and applying it to the passages. Ranking is plain term overlap; it is not a
    model of the service's relevance, and no quality number is ever taken from it.
    """

    def __init__(self, documents: Sequence[dict]) -> None:
        self.documents = list(documents)
        self.requests: list[dict] = []

    def search(self, search_text: str | None = None, **kwargs: Any) -> list[dict]:
        self.requests.append({"search_text": search_text, **kwargs})
        allowed = set(kwargs["filter"].split("'")[1].split(","))
        terms = set((search_text or "").lower().split())
        hits = []
        for document in self.documents:
            if not allowed.intersection(document["group_ids"]):
                continue
            overlap = len(terms.intersection(document["content"].lower().split()))
            hits.append({**{k: document[k] for k in kwargs["select"]}, "@search.score": float(overlap)})
        hits.sort(key=lambda h: h["@search.score"], reverse=True)
        return hits[: kwargs["top"]]


class ScriptedChatModel(BaseChatModel):
    """Replays a fixed list of responses and records what it was sent."""

    responses: list[AIMessage]
    seen: list[list[BaseMessage]] = Field(default_factory=list)
    bound_tools: list[str] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> ScriptedChatModel:
        self.bound_tools = [t.name for t in tools]
        return self

    def _generate(
        self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs: Any
    ) -> ChatResult:
        self.seen.append(list(messages))
        index = min(len(self.seen) - 1, len(self.responses) - 1)
        return ChatResult(generations=[ChatGeneration(message=self.responses[index])])
