"""Operator commands: ``storeops <command>``.

data generate     write the deterministic inventory/promotion data set to data/generated/
data chunks       show how the policy corpus is chunked (counts and token sizes), no Azure needed
index create      create or update the Azure AI Search index
index ingest      chunk, embed and upload the policy corpus
cosmos seed       load inventory and promotions into Cosmos DB
ask               ask the deployed stack a question from the terminal, as a given set of audiences
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import asdict
from pathlib import Path

from storeops.chunking import chunk_document, count_tokens
from storeops.config import get_settings
from storeops.corpus import load_policies, read_dataset, write_dataset

POLICY_DIR = Path("data/policies")
DATASET_PATH = Path("data/generated/dataset.json")
GOLD_POLICY = Path("evals/gold_policy.jsonl")
GOLD_STRUCTURED = Path("evals/gold_structured.jsonl")
THRESHOLDS = Path("evals/thresholds.yaml")


def _all_chunks(settings):
    chunks = []
    for document in load_policies(POLICY_DIR):
        chunks.extend(chunk_document(document, settings.chunk_tokens, settings.chunk_overlap_tokens))
    return chunks


def cmd_data_generate(_: argparse.Namespace) -> int:
    dataset = write_dataset(DATASET_PATH)
    print(
        f"wrote {DATASET_PATH}: {len(dataset.stores)} stores, {len(dataset.inventory)} inventory positions, "
        f"{len(dataset.promotions)} store promotions"
    )
    return 0


def cmd_data_chunks(_: argparse.Namespace) -> int:
    settings = get_settings()
    chunks = _all_chunks(settings)
    sizes = [count_tokens(c.embedding_text) for c in chunks]
    print(
        json.dumps(
            {
                "documents": len({c.doc_id for c in chunks}),
                "chunks": len(chunks),
                "chunk_tokens_setting": settings.chunk_tokens,
                "overlap_tokens_setting": settings.chunk_overlap_tokens,
                "tokens_min": min(sizes),
                "tokens_median": int(statistics.median(sizes)),
                "tokens_max": max(sizes),
            },
            indent=2,
        )
    )
    return 0


def cmd_index_create(_: argparse.Namespace) -> int:
    from storeops.azure_clients import search_index_client
    from storeops.search_index import build_index

    settings = get_settings()
    index = search_index_client(settings).create_or_update_index(build_index(settings))
    print(f"index '{index.name}' ready with {len(index.fields)} fields")
    return 0


def cmd_index_ingest(_: argparse.Namespace) -> int:
    from storeops.azure_clients import embedder, search_client
    from storeops.search_index import ingest

    settings = get_settings()
    client = search_client(settings)

    def upload(documents: list[dict]) -> None:
        results = client.merge_or_upload_documents(documents)
        failed = [r.key for r in results if not r.succeeded]
        if failed:
            raise RuntimeError(f"upload failed for {failed}")

    count = ingest(_all_chunks(settings), embedder(settings), upload, settings)
    print(f"ingested {count} passages into '{settings.search_index}'")
    return 0


def cmd_cosmos_seed(_: argparse.Namespace) -> int:
    from storeops.azure_clients import cosmos_database

    settings = get_settings()
    dataset = read_dataset(DATASET_PATH)
    database = cosmos_database(settings)
    for name, rows in (("inventory", dataset.inventory), ("promotions", dataset.promotions)):
        container = database.get_container_client(name)
        for row in rows:
            container.upsert_item(asdict(row))
        print(f"upserted {len(rows)} items into '{name}'")
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    from storeops.agent import Caller
    from storeops.azure_clients import build_agent

    settings = get_settings()
    caller = Caller(
        user_id="cli",
        group_ids=tuple(settings.group_id_for(k) for k in args.groups.split(",")),
        home_store=args.store,
    )
    result = build_agent(settings).ask(args.question, caller)
    print(result.answer)
    for citation in result.citations:
        print(f"  - {citation['doc_id']}#{citation['section']} (v{citation['version']})")
    print(f"tools: {result.tool_calls}  tokens: {result.usage}", file=sys.stderr)
    return 0


def cmd_eval_gold(_: argparse.Namespace) -> int:
    from storeops.evaluation import build_structured_gold

    rows = build_structured_gold(read_dataset(DATASET_PATH))
    GOLD_STRUCTURED.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    print(f"wrote {GOLD_STRUCTURED}: {len(rows)} questions")
    return 0


def cmd_eval_run(args: argparse.Namespace) -> int:
    import subprocess
    from datetime import UTC, datetime

    from storeops import evaluation
    from storeops.azure_clients import build_agent, embedder, search_client
    from storeops.retrieval import PolicyRetriever

    settings = get_settings()
    policy_gold = evaluation.load_gold(GOLD_POLICY)
    embed = embedder(settings)
    retriever = PolicyRetriever(
        search_client(settings),
        lambda query: embed([query])[0],
        semantic_configuration=settings.semantic_configuration,
        knn_candidates=settings.knn_candidates,
    )
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    report: dict = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": commit or "uncommitted",
        "chat_model": settings.chat_deployment,
        "embedding_model": settings.embedding_model,
        "embedding_dimensions": settings.embedding_dimensions,
        "search_index": settings.search_index,
        "retrieval": evaluation.evaluate_retrieval(
            lambda q, groups, mode, k: retriever.search(q, groups, mode=mode, top_k=k),
            policy_gold,
            settings.group_id_for,
            k=settings.top_k,
        ),
    }
    if not args.retrieval_only:
        agent = build_agent(settings)
        gold = policy_gold + evaluation.load_gold(GOLD_STRUCTURED)
        report["answers"] = evaluation.evaluate_answers(agent.ask, gold, settings.group_id_for)
    thresholds = evaluation.load_thresholds(THRESHOLDS)
    if args.retrieval_only:
        thresholds = {"retrieval": thresholds.get("retrieval")}
    report["gate_violations"] = evaluation.check_gate(report, thresholds)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = report["generated_at"].replace(":", "").replace("+0000", "Z")
    (out / f"{stamp}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    markdown = evaluation.render_markdown(report)
    (out / f"{stamp}.md").write_text(markdown, encoding="utf-8")
    print(markdown)
    return 1 if report["gate_violations"] else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="storeops", description=__doc__.splitlines()[0])
    groups = parser.add_subparsers(dest="group", required=True)

    data = groups.add_parser("data").add_subparsers(dest="command", required=True)
    data.add_parser("generate").set_defaults(func=cmd_data_generate)
    data.add_parser("chunks").set_defaults(func=cmd_data_chunks)

    index = groups.add_parser("index").add_subparsers(dest="command", required=True)
    index.add_parser("create").set_defaults(func=cmd_index_create)
    index.add_parser("ingest").set_defaults(func=cmd_index_ingest)

    cosmos = groups.add_parser("cosmos").add_subparsers(dest="command", required=True)
    cosmos.add_parser("seed").set_defaults(func=cmd_cosmos_seed)

    ask = groups.add_parser("ask")
    ask.add_argument("question")
    ask.add_argument("--groups", default="all-staff", help="comma-separated audience keys")
    ask.add_argument("--store", default=None, help="home store, e.g. LM-103")
    ask.set_defaults(func=cmd_ask)

    evals = groups.add_parser("eval").add_subparsers(dest="command", required=True)
    evals.add_parser("gold").set_defaults(func=cmd_eval_gold)
    run = evals.add_parser("run")
    run.add_argument(
        "--retrieval-only", action="store_true", help="skip the answer evaluation (no model calls)"
    )
    run.add_argument("--out", default="evals/reports")
    run.set_defaults(func=cmd_eval_run)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
