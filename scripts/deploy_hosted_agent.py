"""Package the stock-and-promotions agent as a flat source zip and deploy it as a Foundry hosted agent.

    uv run --extra foundry python scripts/deploy_hosted_agent.py

No container registry is involved: Foundry builds the environment from requirements.txt ("remote_build").
Needs FOUNDRY_PROJECT_ENDPOINT, STOREOPS_COSMOS_ENDPOINT and STOREOPS_OPENAI_ENDPOINT (read from
.azure-outputs.json if unset).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import time
import zipfile
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import CodeConfiguration, HostedAgentDefinition, ProtocolVersionRecord
from azure.identity import DefaultAzureCredential

ROOT = Path(__file__).resolve().parents[1]
AGENT_NAME = "stock-and-promotions"
AGENT_DIR = ROOT / "agents" / "stock_and_promotions"
# Only the modules the hosted agent imports; nothing that needs the search or evaluation dependencies.
PACKAGE_MODULES = ("__init__.py", "agent.py", "config.py", "corpus.py", "retrieval.py", "store_data.py")


def build_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(AGENT_DIR / "main.py", "main.py")
        archive.write(AGENT_DIR / "requirements.txt", "requirements.txt")
        for module in PACKAGE_MODULES:
            archive.write(ROOT / "src" / "storeops" / module, f"storeops/{module}")
    return buffer.getvalue()


def settings() -> tuple[str, str, str]:
    outputs_path = ROOT / ".azure-outputs.json"
    outputs = (
        {k.upper(): v["value"] for k, v in json.loads(outputs_path.read_text()).items()}
        if outputs_path.exists()
        else {}
    )
    project = os.environ.get("FOUNDRY_PROJECT_ENDPOINT") or outputs["FOUNDRY_PROJECT_ENDPOINT"]
    cosmos = os.environ.get("STOREOPS_COSMOS_ENDPOINT") or outputs["STOREOPS_COSMOS_ENDPOINT"]
    openai = os.environ.get("STOREOPS_OPENAI_ENDPOINT") or outputs["STOREOPS_OPENAI_ENDPOINT"]
    return project, cosmos, openai


def main() -> None:
    project_endpoint, cosmos_endpoint, openai_endpoint = settings()
    code = build_zip()
    project = AIProjectClient(endpoint=project_endpoint, credential=DefaultAzureCredential())
    created = project.agents.create_version_from_code(
        agent_name=AGENT_NAME,
        definition=HostedAgentDefinition(
            cpu="0.5",
            memory="1Gi",
            code_configuration=CodeConfiguration(
                runtime="python_3_13", entry_point=["python", "main.py"], dependency_resolution="remote_build"
            ),
            protocol_versions=[ProtocolVersionRecord(protocol="responses", version="2.0.0")],
            environment_variables={
                "AZURE_AI_MODEL_DEPLOYMENT_NAME": "chat",
                "STOREOPS_COSMOS_ENDPOINT": cosmos_endpoint,
                "STOREOPS_OPENAI_ENDPOINT": openai_endpoint,
                "PYTHONNOUSERSITE": "1",
            },
        ),
        code=(f"{AGENT_NAME}.zip", code, "application/zip"),
        code_zip_sha256=hashlib.sha256(code).hexdigest(),
        description="LangGraph agent for stock and promotion questions, deployed from source as a hosted agent.",
    )
    print(f"created {AGENT_NAME} version {created.version} ({len(code)} byte zip)")
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        version = project.agents.get_version(agent_name=AGENT_NAME, agent_version=created.version)
        status = version["status"]
        print(f"status: {status}")
        if status == "active":
            print(json.dumps(version.as_dict(), indent=2, default=str)[:3000])
            return
        if status == "failed":
            raise SystemExit(f"provisioning failed: {version.get('error')}")
        time.sleep(15)
    raise SystemExit("timed out waiting for the agent to become active")


if __name__ == "__main__":
    main()
