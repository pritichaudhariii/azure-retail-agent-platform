"""The store-operations orchestrator: a small LangGraph tool-calling loop.

Design rules worth knowing before reading the code:

* The caller's identity never passes through the model. Group memberships travel in the run
  configuration, and tools read them from there. The model can choose *what* to search for; it cannot
  choose *as whom*.
* Tools are read-only and narrow: one partition-scoped inventory lookup, one promotion lookup, one
  permission-trimmed policy search. Arguments are validated before any backend is called.
* The loop is bounded (``max_steps``). A run that does not converge returns a refusal, not a guess.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from opentelemetry import trace

from storeops.retrieval import Passage, PolicyRetriever
from storeops.store_data import StoreData

_tracer = trace.get_tracer("storeops.agent")

SYSTEM_PROMPT = """You are the store-operations assistant for Larkfield Markets staff.

Answer only from tool results. You have three tools:
- check_inventory: on-hand, on-order and reorder data for a product at one store.
- list_promotions: promotions active at one store on a given date.
- search_policies: company policy and procedure passages the current user is permitted to read.

Rules:
- If the question needs a store and none is given, use the user's home store: {home_store}.
- Today's date is {today}. Convert relative dates ("this Friday") to ISO dates before calling a tool.
- For policy answers, cite each claim as [doc_id#Section] using the doc_id and section of the passage.
- If the tools return nothing relevant, say you could not find it in the documents available to this
  user. Do not answer from general knowledge and do not speculate about documents you cannot see.
- Be brief and specific: quantities, dates, limits, who approves.
"""

REFUSAL = "I could not complete that request within the allowed number of steps. Please rephrase it."


@dataclass(frozen=True)
class Caller:
    user_id: str
    group_ids: tuple[str, ...]
    home_store: str | None = None


@dataclass
class AgentResult:
    answer: str
    citations: list[dict] = field(default_factory=list)
    tool_calls: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


def _caller(config: RunnableConfig) -> Caller:
    caller = (config.get("configurable") or {}).get("caller")
    if not isinstance(caller, Caller):
        raise PermissionError("no caller context on this run")
    return caller


def build_tools(store_data: StoreData, retriever: PolicyRetriever | None) -> list:
    """The tool set. Without a retriever the policy tool is left out (used by the Foundry-hosted variant)."""
    valid_stores = set(store_data.store_ids())

    def _check_store(store_id: str) -> str | None:
        if store_id not in valid_stores:
            return f"Unknown store '{store_id}'. Valid stores: {', '.join(sorted(valid_stores))}."
        return None

    @tool
    def check_inventory(store_id: str, product: str) -> str:
        """Look up stock for a product at one store.

        Args:
            store_id: Store identifier such as LM-103.
            product: Product name (or part of it) or an exact SKU such as SKU-1014.
        """
        if error := _check_store(store_id):
            return error
        rows = store_data.find_inventory(store_id, product)
        return json.dumps(rows) if rows else f"No product matching '{product}' at {store_id}."

    @tool
    def list_promotions(store_id: str, on_date: str, department: str | None = None) -> str:
        """List promotions active at a store on a date.

        Args:
            store_id: Store identifier such as LM-103.
            on_date: ISO date (YYYY-MM-DD).
            department: Optional department name, e.g. Dairy.
        """
        if error := _check_store(store_id):
            return error
        try:
            day = date.fromisoformat(on_date)
        except ValueError:
            return f"'{on_date}' is not an ISO date (YYYY-MM-DD)."
        rows = store_data.promotions_on(store_id, day, department)
        return json.dumps(rows) if rows else f"No promotions active at {store_id} on {on_date}."

    @tool(response_format="content_and_artifact")
    def search_policies(query: str, config: RunnableConfig) -> tuple[str, list[Passage]]:
        """Search company policies and procedures. Returns only passages the current user may read.

        Args:
            query: What to look for, in plain language.
        """
        assert retriever is not None
        passages = retriever.search(query, _caller(config).group_ids)
        if not passages:
            return "No passages found in the documents available to this user.", []
        rendered = "\n\n".join(
            f"[{p.doc_id}#{p.section}] (version {p.version})\n{p.content}" for p in passages
        )
        return rendered, passages

    if retriever is None:
        return [check_inventory, list_promotions]
    return [check_inventory, list_promotions, search_policies]


def build_graph(model: BaseChatModel, tools: list, max_steps: int, system_prompt: str | None = None):
    """Compile the tool loop. ``system_prompt`` is for hosts that pass only the user's messages."""
    bound = model.bind_tools(tools)

    def call_model(state: MessagesState) -> dict:
        messages = state["messages"]
        if system_prompt is not None:
            messages = [SystemMessage(system_prompt), *messages]
        return {"messages": [bound.invoke(messages)]}

    def route(state: MessagesState) -> str:
        """Run the requested tools, unless the model has used up its step budget."""
        if tools_condition(state) == END:
            return END
        model_turns = sum(isinstance(m, AIMessage) for m in state["messages"])
        return "tools" if model_turns < max_steps else END

    graph = StateGraph(MessagesState)
    graph.add_node("model", call_model)
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", route, {"tools": "tools", END: END})
    graph.add_edge("tools", "model")
    return graph.compile()


class StoreOpsAgent:
    def __init__(
        self,
        model: BaseChatModel,
        store_data: StoreData,
        retriever: PolicyRetriever,
        *,
        agent_name: str = "storeops-orchestrator",
        max_steps: int = 8,
    ) -> None:
        self._graph = build_graph(model, build_tools(store_data, retriever), max_steps)
        self._agent_name = agent_name
        self._max_steps = max_steps

    def ask(self, question: str, caller: Caller, *, today: date | None = None) -> AgentResult:
        system = SYSTEM_PROMPT.format(
            home_store=caller.home_store or "not set; ask which store",
            today=(today or date.today()).isoformat(),
        )
        with _tracer.start_as_current_span(f"invoke_agent {self._agent_name}") as span:
            span.set_attribute("gen_ai.operation.name", "invoke_agent")
            span.set_attribute("gen_ai.agent.name", self._agent_name)
            span.set_attribute("gen_ai.agent.id", self._agent_name)
            span.set_attribute("enduser.id", caller.user_id)
            state = self._graph.invoke(
                {"messages": [SystemMessage(system), HumanMessage(question)]},
                config={"configurable": {"caller": caller}, "recursion_limit": self._max_steps * 2 + 5},
            )
            result = _summarise(state["messages"])
            span.set_attribute("storeops.outcome", "step_limit" if result.answer == REFUSAL else "answered")
            span.set_attribute("storeops.tool_calls", result.tool_calls)
            span.set_attribute("gen_ai.usage.input_tokens", result.usage.get("input_tokens", 0))
            span.set_attribute("gen_ai.usage.output_tokens", result.usage.get("output_tokens", 0))
            return result


def _summarise(messages: list[Any]) -> AgentResult:
    usage = {"input_tokens": 0, "output_tokens": 0}
    tool_calls: list[str] = []
    citations: dict[str, dict] = {}
    for message in messages:
        if isinstance(message, AIMessage):
            tool_calls.extend(call["name"] for call in message.tool_calls)
            if message.usage_metadata:
                usage["input_tokens"] += message.usage_metadata.get("input_tokens", 0)
                usage["output_tokens"] += message.usage_metadata.get("output_tokens", 0)
        elif isinstance(message, ToolMessage) and message.artifact:
            for passage in message.artifact:
                citations.setdefault(
                    passage.id,
                    {
                        "doc_id": passage.doc_id,
                        "title": passage.title,
                        "section": passage.section,
                        "version": passage.version,
                    },
                )
    final = messages[-1]
    if (
        isinstance(final, AIMessage)
        and not final.tool_calls
        and isinstance(final.content, str)
        and final.content
    ):
        answer = final.content
    else:
        # The run ended on an unanswered tool request: the step budget ran out.
        answer = REFUSAL
    return AgentResult(answer=answer, citations=list(citations.values()), tool_calls=tool_calls, usage=usage)
