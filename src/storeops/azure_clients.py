"""Construction of the real Azure clients. Everything authenticates with Microsoft Entra ID.

``DefaultAzureCredential`` resolves to the workload's managed identity in Azure and to the developer's
``az login`` session locally, so the same code path runs in both places and no key exists to leak.
"""

from __future__ import annotations

from functools import lru_cache

from azure.identity import DefaultAzureCredential, get_bearer_token_provider

from storeops.agent import StoreOpsAgent
from storeops.config import Settings
from storeops.corpus import STORES
from storeops.retrieval import PolicyRetriever
from storeops.store_data import CosmosStoreData

COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"


@lru_cache
def credential() -> DefaultAzureCredential:
    return DefaultAzureCredential()


def openai_client(settings: Settings):
    from openai import AzureOpenAI

    return AzureOpenAI(
        azure_endpoint=settings.openai_endpoint,
        api_version=settings.openai_api_version,
        azure_ad_token_provider=get_bearer_token_provider(credential(), COGNITIVE_SCOPE),
    )


def embedder(settings: Settings):
    client = openai_client(settings)

    def embed(texts: list[str]) -> list[list[float]]:
        response = client.embeddings.create(
            model=settings.embedding_deployment, input=texts, dimensions=settings.embedding_dimensions
        )
        return [item.embedding for item in sorted(response.data, key=lambda d: d.index)]

    return embed


def search_client(settings: Settings):
    from azure.search.documents import SearchClient

    return SearchClient(settings.search_endpoint, settings.search_index, credential())


def search_index_client(settings: Settings):
    from azure.search.documents.indexes import SearchIndexClient

    return SearchIndexClient(settings.search_endpoint, credential())


def cosmos_database(settings: Settings):
    from azure.cosmos import CosmosClient

    return CosmosClient(settings.cosmos_endpoint, credential=credential()).get_database_client(
        settings.cosmos_database
    )


def chat_model(settings: Settings):
    from langchain_openai import AzureChatOpenAI

    return AzureChatOpenAI(
        azure_endpoint=settings.openai_endpoint,
        azure_deployment=settings.chat_deployment,
        api_version=settings.openai_api_version,
        azure_ad_token_provider=get_bearer_token_provider(credential(), COGNITIVE_SCOPE),
        temperature=0,
        timeout=30,
        max_retries=2,
    )


def build_agent(settings: Settings) -> StoreOpsAgent:
    embed = embedder(settings)
    retriever = PolicyRetriever(
        search_client(settings),
        lambda query: embed([query])[0],
        semantic_configuration=settings.semantic_configuration,
        top_k=settings.top_k,
        knn_candidates=settings.knn_candidates,
    )
    store_data = CosmosStoreData(cosmos_database(settings), [store_id for store_id, _, _ in STORES])
    return StoreOpsAgent(
        chat_model(settings),
        store_data,
        retriever,
        agent_name=settings.agent_name,
        max_steps=settings.max_agent_steps,
    )
