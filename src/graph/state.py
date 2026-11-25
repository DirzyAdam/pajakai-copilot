"""Definisi PajakAgentState dan custom reducer untuk paralelisasi & multi-turn LangGraph."""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

from src.schemas import FXConversionResult, ReflectionAudit, RouterDecision

RESET_SENTINEL = "__RESET__"


def resettable_list_reducer(existing: list[str] | None, update: list[str] | None) -> list[str]:
    """Reducer daftar yang mendukung fan-out paralel sekaligus reset bersih di awal giliran."""
    current = list(existing) if existing else []
    if not update:
        return current
    if update[0] == RESET_SENTINEL:
        return list(update[1:])
    return current + list(update)


class PajakAgentState(TypedDict, total=False):
    """State terstruktur antar node pada PajakAI Copilot StateGraph."""

    messages: Annotated[list[AnyMessage], add_messages]
    router_decision: RouterDecision | None
    retrieved_legal_docs: list[dict[str, Any]]
    sql_lookup_result: dict[str, Any] | None
    executed_sql_queries: Annotated[list[str], resettable_list_reducer]
    fx_rate_info: FXConversionResult | None
    calculation_result: dict[str, Any] | None
    draft_answer: str
    reflection_audit: ReflectionAudit | None
    reflection_count: int
    node_trajectory: Annotated[list[str], resettable_list_reducer]
    final_answer: str
