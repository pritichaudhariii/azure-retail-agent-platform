"""Create the two Foundry agents that need no deployment: the linked external agent and the prompt agent.

    uv run --extra foundry python scripts/foundry_agents.py link-external
    uv run --extra foundry python scripts/foundry_agents.py create-prompt
    uv run --extra foundry python scripts/foundry_agents.py ask policy-helper "Can I refund without a receipt?"
    uv run --extra foundry python scripts/foundry_agents.py grant-hosted-roles

The hosted agent is deployed by scripts/deploy_hosted_agent.py. Reads FOUNDRY_PROJECT_ENDPOINT from the
environment or .azure-outputs.json, and the audience group IDs from STOREOPS_GROUP_IDS or .groups.json.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import (
    AISearchIndexResource,
    AzureAISearchQueryType,
    AzureAISearchTool,
    AzureAISearchToolResource,
    ExternalAgentDefinition,
    PromptAgentDefinition,
)
from azure.identity import DefaultAzureCredential

ROOT = Path(__file__).resolve().parents[1]
EXTERNAL_AGENT = "storeops-orchestrator"  # must equal the gen_ai.agent.id the orchestrator emits
PROMPT_AGENT = "policy-helper"
HOSTED_AGENT = "stock-and-promotions"
SEARCH_CONNECTION = "policies-search"

PROMPT_INSTRUCTIONS = (
    "You answer Larkfield Markets policy questions for store staff. Use the search tool for every question "
    "and answer only from what it returns. Name the policy and section you used. If the tool returns nothing "
    "relevant, say you could not find it."
)


def outputs() -> dict[str, str]:
    path = ROOT / ".azure-outputs.json"
    return {k.upper(): v["value"] for k, v in json.loads(path.read_text()).items()} if path.exists() else {}


def project_client() -> AIProjectClient:
    endpoint = os.environ.get("FOUNDRY_PROJECT_ENDPOINT") or outputs()["FOUNDRY_PROJECT_ENDPOINT"]
    return AIProjectClient(endpoint=endpoint, credential=DefaultAzureCredential())


def all_staff_group_id() -> str:
    raw = os.environ.get("STOREOPS_GROUP_IDS") or (ROOT / ".groups.json").read_text()
    return json.loads(raw)["all-staff"]


def link_external(_: argparse.Namespace) -> None:
    """Register the Container Apps orchestrator. Foundry stores metadata only; traces are matched by ID."""
    agent = project_client().agents.create_version(
        agent_name=EXTERNAL_AGENT,
        description=(
            "Store-operations orchestrator (LangGraph) running on Azure Container Apps. Linked for tracing and "
            "evaluation; Foundry does not host or invoke it."
        ),
        definition=ExternalAgentDefinition(otel_agent_id=EXTERNAL_AGENT),
    )
    print(
        f"linked {agent.name} v{agent.version}; traces match gen_ai.agent.id = {agent.definition.otel_agent_id}"
    )


def create_prompt(_: argparse.Namespace) -> None:
    """A no-code agent over the same index, limited by a fixed filter to documents every employee may read.

    The search tool applies one filter to every query; it has no notion of the calling user. That is why
    this agent is confined to the all-staff audience, and why per-user trimming lives in the orchestrator.
    The tool runs keyword + semantic ranking: its vector modes need an index-side vectorizer, which this
    index does not define (queries are embedded by the caller).
    """
    project = project_client()
    connection = project.connections.get(SEARCH_CONNECTION)
    agent = project.agents.create_version(
        agent_name=PROMPT_AGENT,
        description=(
            "Prompt agent: answers all-staff policy questions from the policies index. No code; a fixed "
            "filter limits it to documents every employee may read."
        ),
        definition=PromptAgentDefinition(
            model="chat",
            instructions=PROMPT_INSTRUCTIONS,
            tools=[
                AzureAISearchTool(
                    azure_ai_search=AzureAISearchToolResource(
                        indexes=[
                            AISearchIndexResource(
                                project_connection_id=connection.id,
                                index_name="policies",
                                query_type=AzureAISearchQueryType.SEMANTIC,
                                top_k=5,
                                filter=f"group_ids/any(g: g eq '{all_staff_group_id()}')",
                            )
                        ]
                    )
                )
            ],
        ),
    )
    print(f"created {agent.name} v{agent.version}")


def ask(args: argparse.Namespace) -> None:
    with project_client().get_openai_client(agent_name=args.agent) as client:
        response = client.responses.create(input=args.question)
    if response.status != "completed":
        raise SystemExit(f"{response.status}: {response.error}")
    print(response.output_text)
    print(f"\ntokens in/out: {response.usage.input_tokens}/{response.usage.output_tokens}")


def grant_hosted_roles(args: argparse.Namespace) -> None:
    """Give the hosted agent's own identity the two data-plane roles it needs.

    The identity exists only after the first deployment, so this cannot be part of the Bicep template.
    """
    version = project_client().agents.get(agent_name=HOSTED_AGENT).versions.latest
    principal = version["instance_identity"]["principal_id"]
    group = args.resource_group

    def az(*command: str) -> str:
        return subprocess.run(["az", *command], check=True, capture_output=True, text=True).stdout.strip()

    account = az("cognitiveservices", "account", "list", "-g", group, "--query", "[0].{id:id}", "-o", "tsv")
    cosmos_name = az("cosmosdb", "list", "-g", group, "--query", "[0].name", "-o", "tsv")
    cosmos_id = az("cosmosdb", "show", "-g", group, "-n", cosmos_name, "--query", "id", "-o", "tsv")
    az(
        "role", "assignment", "create", "--assignee-object-id", principal, "--assignee-principal-type",
        "ServicePrincipal", "--role", "Cognitive Services OpenAI User", "--scope", account,
    )  # fmt: skip
    az(
        "cosmosdb", "sql", "role", "assignment", "create", "-g", group, "-a", cosmos_name, "--role-definition-id",
        "00000000-0000-0000-0000-000000000001", "--principal-id", principal, "--scope", cosmos_id,
    )  # fmt: skip
    print(f"granted model and Cosmos DB read access to {HOSTED_AGENT} ({principal})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("link-external").set_defaults(func=link_external)
    commands.add_parser("create-prompt").set_defaults(func=create_prompt)
    asking = commands.add_parser("ask")
    asking.add_argument("agent", choices=[PROMPT_AGENT, HOSTED_AGENT])
    asking.add_argument("question")
    asking.set_defaults(func=ask)
    granting = commands.add_parser("grant-hosted-roles")
    granting.add_argument("--resource-group", default="rg-storeops-eval")
    granting.set_defaults(func=grant_hosted_roles)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
