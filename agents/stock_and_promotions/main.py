"""Foundry hosted agent: stock and promotions.

The same LangGraph tool loop as the Container Apps orchestrator, packaged as source code and run by
Foundry Agent Service behind the Responses protocol. It carries only the two tools that need no per-user
permission check: Foundry does not forward the caller's Authorization header to a hosted agent, so
permission-trimmed policy search stays in the orchestrator, where the user's token is validated.

Identity: the platform gives this agent its own Microsoft Entra identity. That identity has been granted
"Cognitive Services OpenAI User" on the Foundry account and the Cosmos DB data-reader role; there are no keys
in the code or its environment.
"""

import os
from datetime import date

from azure.cosmos import CosmosClient
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from langchain_azure_ai.agents.hosting import ResponsesHostServer
from langchain_openai import AzureChatOpenAI

from storeops.agent import build_graph, build_tools
from storeops.corpus import STORES
from storeops.store_data import CosmosStoreData

SYSTEM_PROMPT = """You answer stock and promotion questions for Larkfield Markets store staff.

Answer only from tool results:
- check_inventory: on-hand, on-order and reorder data for a product at one store.
- list_promotions: promotions active at one store on a given date.

Today's date is {today}. Convert relative dates to ISO dates before calling a tool. If no store is named,
ask which store (valid stores: {stores}). You do not have access to company policy documents; say so if
asked. Be brief and specific.
"""


def build_chat_model(credential: DefaultAzureCredential) -> AzureChatOpenAI:
    # The agent's identity holds "Cognitive Services OpenAI User" on the Foundry account and calls the
    # model deployment directly, exactly as the Container Apps orchestrator does.
    return AzureChatOpenAI(
        azure_endpoint=os.environ["STOREOPS_OPENAI_ENDPOINT"],
        azure_deployment=os.environ.get("AZURE_AI_MODEL_DEPLOYMENT_NAME", "chat"),
        api_version=os.environ.get("STOREOPS_OPENAI_API_VERSION", "2024-10-21"),
        azure_ad_token_provider=get_bearer_token_provider(
            credential, "https://cognitiveservices.azure.com/.default"
        ),
        temperature=0,
        timeout=30,
        max_retries=2,
    )


def main() -> None:
    credential = DefaultAzureCredential()
    store_ids = [store_id for store_id, _, _ in STORES]
    database = CosmosClient(
        os.environ["STOREOPS_COSMOS_ENDPOINT"], credential=credential
    ).get_database_client(os.environ.get("STOREOPS_COSMOS_DATABASE", "storeops"))
    graph = build_graph(
        build_chat_model(credential),
        build_tools(CosmosStoreData(database, store_ids), retriever=None),
        max_steps=6,
        system_prompt=SYSTEM_PROMPT.format(today=date.today().isoformat(), stores=", ".join(store_ids)),
    )
    ResponsesHostServer(graph).run(port=int(os.environ.get("PORT", "8088")))


if __name__ == "__main__":
    main()
