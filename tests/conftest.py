"""Utilitas dan test doubles bersama (shared mocks) untuk suite pengujian PajakAI Copilot."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage


class FakeStructuredRunnable:
    """Stub asinkron deterministik untuk menguji rantai LLM with_structured_output()."""

    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def ainvoke(self, messages: Any, config: Any = None) -> Any:
        """Kembalikan respons terstruktur berikutnya sesuai urutan pemanggilan."""
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        item = self._responses[idx]
        return item(messages) if callable(item) else item


class FakeChatModel:
    """Mock ChatModel deterministik untuk menguji StateGraph & API tanpa biaya token LLM."""

    def __init__(
        self,
        *,
        text_responses: list[str] | None = None,
        structured_map: dict[type, list[Any]] | None = None,
    ) -> None:
        self._text_responses = list(text_responses or ["Jawaban mock dengan PP 58/2023."])
        self._text_calls = 0
        self._structured_map = structured_map or {}
        self._structured_runners: dict[type, FakeStructuredRunnable] = {}

    def with_structured_output(self, schema: type, **_: Any) -> FakeStructuredRunnable:
        """Kembalikan stub structured output yang terikat ke skema Pydantic tertentu."""
        if schema not in self._structured_runners:
            self._structured_runners[schema] = FakeStructuredRunnable(
                self._structured_map.get(schema, [])
            )
        return self._structured_runners[schema]

    async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
        """Kembalikan AIMessage teks deterministik secara berurutan."""
        idx = min(self._text_calls, len(self._text_responses) - 1)
        self._text_calls += 1
        return AIMessage(content=self._text_responses[idx])
