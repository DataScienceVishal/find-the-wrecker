"""CrewAI's LLM interface, implemented on top of the repo's adapter.

CrewAI ships its own client for every vendor. Giving an agent one of those would
go around the spend ledger and the budget check, so every agent gets an
AdapterLLM instead, and llm/adapter.py stays the only code that talks to Azure.

Copied from catch-rate's src/catch_rate/llm_bridge.py.
"""

from __future__ import annotations

from typing import Any

from crewai import BaseLLM
from pydantic import Field

from deadpan.llm.adapter import Message, Provider, UnusableReply, unusable

# A statement or a vote is a few hundred characters, but gpt-5-mini spends its
# hidden reasoning out of the same allowance, and a low limit comes back empty.
MAX_OUTPUT_TOKENS = 2_000


def to_messages(messages: str | list[dict[str, Any]]) -> list[Message]:
    if isinstance(messages, str):
        return [Message("user", messages)]
    converted = []
    for message in messages:
        content = message.get("content")
        if not isinstance(content, str):
            raise TypeError(
                f"{message.get('role')!r} message carries {type(content).__name__} "
                "content; AdapterLLM passes plain text only"
            )
        converted.append(Message(message["role"], content))
    return converted


class AdapterLLM(BaseLLM):
    adapter: Provider
    # Without a figure BaseLLM assumes 4,096 tokens, and CrewAI summarises a
    # conversation once a prompt passes 85% of the window, adding calls nobody
    # planned. At 128,000 that point is 108,800 tokens, far past any game's
    # prompt.
    context_window_size: int | None = Field(default=128_000, strict=True)

    def call(
        self,
        messages: str | list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        callbacks: list[Any] | None = None,
        available_functions: dict[str, Any] | None = None,
        from_task: Any = None,
        from_agent: Any = None,
        response_model: Any = None,
    ) -> str:
        completion = self.adapter.complete(
            to_messages(messages), max_output_tokens=MAX_OUTPUT_TOKENS
        )
        self._track_token_usage_internal(
            {
                "prompt_tokens": completion.prompt_tokens,
                "completion_tokens": completion.completion_tokens,
                "total_tokens": completion.total_tokens,
            }
        )
        # Raised, never handed to CrewAI: given an empty reply, CrewAI asks again
        # and pays again. The game's own one-retry rule decides what happens next.
        problem = unusable(completion, MAX_OUTPUT_TOKENS)
        if problem is not None:
            raise problem
        text = self._apply_stop_words(completion.text)
        if not text.strip():
            raise UnusableReply(
                f"Nothing in the reply came before CrewAI's stop words "
                f"{self.stop_sequences}; it began {completion.text[:80]!r}."
            )
        return text

    def supports_function_calling(self) -> bool:
        return False

    def supports_stop_words(self) -> bool:
        return False
