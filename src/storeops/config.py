"""Runtime configuration.

Every value comes from environment variables (prefix ``STOREOPS_``). There are no keys or connection
secrets here on purpose: every Azure dependency is reached with a Microsoft Entra identity
(managed identity in Azure, the developer's ``az login`` locally).
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# The four audiences used by the document corpus. Each maps to one Entra security group.
GROUP_KEYS = ("all-staff", "store-managers", "loss-prevention", "people-team")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STOREOPS_", env_file=".env", extra="ignore")

    # --- models (Azure OpenAI in Microsoft Foundry) ---
    openai_endpoint: str = ""
    openai_api_version: str = "2024-10-21"
    chat_deployment: str = "chat"
    embedding_deployment: str = "embedding"
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536

    # --- retrieval (Azure AI Search) ---
    search_endpoint: str = ""
    search_index: str = "policies"
    semantic_configuration: str = "policies-semantic"
    chunk_tokens: int = 400
    chunk_overlap_tokens: int = 60
    top_k: int = 5  # passages handed to the model
    knn_candidates: int = 50  # nearest neighbours fetched by the vector leg before fusion

    # --- structured data (Azure Cosmos DB for NoSQL) ---
    cosmos_endpoint: str = ""
    cosmos_database: str = "storeops"

    # --- identity ---
    auth_mode: Literal["entra", "dev"] = "entra"
    tenant_id: str = ""
    api_audience: str = ""  # application (client) ID or app ID URI of the API registration
    required_scope: str = "Assistant.Ask"
    # {"all-staff": "<group object id>", ...}; written by scripts/entra-setup.sh
    group_ids: dict[str, str] = Field(default_factory=dict)

    # Browser origins allowed to call the API directly (the web front end). Empty = no CORS headers.
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- telemetry ---
    applicationinsights_connection_string: str = ""
    agent_name: str = "storeops-orchestrator"

    # --- agent ---
    max_agent_steps: int = 8

    @field_validator("group_ids", mode="before")
    @classmethod
    def _parse_group_ids(cls, value: object) -> object:
        if isinstance(value, str):
            return json.loads(value) if value.strip() else {}
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    def audience_keys_for(self, group_ids: tuple[str, ...] | list[str]) -> list[str]:
        """Translate group object IDs back to audience keys, for display only."""
        by_id = {object_id: key for key, object_id in self.group_ids.items()}
        return sorted(by_id[g] for g in group_ids if g in by_id)

    def group_id_for(self, key: str) -> str:
        try:
            return self.group_ids[key]
        except KeyError as exc:
            raise KeyError(f"No Entra group object ID configured for audience '{key}'") from exc


@lru_cache
def get_settings() -> Settings:
    return Settings()
