"""The only module that sends a request to Azure.

`AzureProvider()` refuses to build without an endpoint and a key, so nothing
downstream gets a reply that Azure did not write. Copied from catch-rate's
src/llm/adapter.py.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable
from urllib.parse import urlparse

import openai

from deadpan.llm.budget import BudgetExceeded, SpendLedger

# server/app.py imports env_number from this module as well.
from deadpan.llm.env import env_number

# gpt-5-mini and the other reasoning deployments reject a non-default
# temperature with HTTP 400, and they want max_completion_tokens rather than
# max_tokens.
REASONING_PREFIXES = ("gpt-5", "o1", "o3", "o4")


@dataclass(frozen=True)
class Message:
    role: str
    content: str


@dataclass(frozen=True)
class Completion:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""
    finish_reason: str = ""

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class UnusableReply(RuntimeError):
    """Azure answered and billed for it, but the reply holds no answer to act on.

    Either Azure ended it, at the output ceiling or with its content filter, or it
    came back empty.
    """


class ReasoningBudgetExhausted(UnusableReply):
    """The deployment hit its token limit before writing any visible text.

    The fix is a larger limit, and asking again at the same limit pays for the
    same failure twice.
    """


class ProviderError(RuntimeError):
    """A request to Azure that failed: an error status, a timeout or a dropped
    connection. AzureProvider raises it in place of the SDK's own exception,
    which stays attached as __cause__.

    The message is the class name of the SDK's exception. `status_code` is the
    HTTP status Azure answered with, or None when no answer came back.
    """

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


CALLS_STOPPED = "the program is stopping, so this call was not sent"


class CallsStopped(RuntimeError):
    """Nothing was sent: AzureProvider.stop_calls() was called, because the
    program is stopping and waits only for the call already out."""


class LedgerUnwritable(BudgetExceeded):
    """The spend ledger could not book a call that Azure had answered and billed.

    It is a BudgetExceeded because the cap can no longer see what is spent, and
    every caller already stops spending on a BudgetExceeded. AzureProvider
    raises it for the call it could not book and for every call after it.
    """


def unusable(completion: Completion, max_output_tokens: int) -> UnusableReply | None:
    """Why a reply cannot stand as the LLM's answer, or None when it can.

    A reply Azure cut counts even when its text would parse, because Azure, not the
    LLM, decided where it ended.
    """
    shown = len(completion.text)
    if completion.finish_reason == "content_filter":
        return UnusableReply(
            "Azure's content filter stopped the reply (finish_reason 'content_filter') "
            f"after {shown} characters of visible text."
        )
    if completion.finish_reason == "length" and not completion.text.strip():
        return ReasoningBudgetExhausted(
            "Azure returned no visible text and finish_reason 'length' after "
            f"{completion.completion_tokens} completion tokens, with "
            f"max_completion_tokens set to {max_output_tokens}. A reasoning deployment "
            "spends hidden reasoning out of max_completion_tokens, so the whole "
            "allowance went on reasoning before any answer was written."
        )
    if completion.finish_reason == "length":
        return UnusableReply(
            f"Azure cut the reply at the {max_output_tokens:,}-token output ceiling "
            f"(finish_reason 'length') after {shown} characters of visible text."
        )
    if not completion.text.strip():
        return UnusableReply(
            "Azure returned no visible text, with finish_reason "
            f"{completion.finish_reason!r}."
        )
    return None


# pydantic validates AdapterLLM.adapter with isinstance, and building that
# validator fails unless the protocol is runtime_checkable.
@runtime_checkable
class Provider(Protocol):
    def complete(
        self, messages: list[Message], *, max_output_tokens: int, **kwargs
    ) -> Completion: ...


@dataclass
class Settings:
    endpoint: str = field(
        default_factory=lambda: os.getenv("AZURE_OPENAI_ENDPOINT", "")
    )
    # Out of the repr, so that a stray log.info(settings) cannot print the key.
    api_key: str = field(
        default_factory=lambda: os.getenv("AZURE_OPENAI_API_KEY", ""), repr=False
    )
    api_version: str = field(
        default_factory=lambda: os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21")
    )
    model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "gpt-5-mini"))
    # Sent only to a deployment that is not a reasoning one: gpt-5-mini rejects
    # any temperature but its default.
    temperature: float = field(
        default_factory=lambda: env_number("LLM_TEMPERATURE", float, 0.3)
    )
    # low keeps the hidden reasoning short, and it is billed as output tokens.
    reasoning_effort: str = field(
        default_factory=lambda: os.getenv("LLM_REASONING_EFFORT", "low")
    )
    # openai's default wait is 600 s a try, three tries in all, and the default
    # here halves it for every run outside the image. The server's image sets
    # 60 s and no retry, and the Dockerfile says why. Nothing recorded how long
    # the pilot's calls took, so the 60 s is a judgement that a reply seldom
    # needs longer.
    timeout_seconds: float = field(
        default_factory=lambda: env_number("LLM_TIMEOUT_SECONDS", float, 300.0)
    )
    max_retries: int = field(
        default_factory=lambda: env_number("LLM_MAX_RETRIES", int, 2)
    )

    @property
    def is_reasoning_model(self) -> bool:
        return self.model.lower().startswith(REASONING_PREFIXES)

    @property
    def uses_v1_api(self) -> bool:
        """True for an endpoint ending /openai/v1: Azure's newer API, which takes
        the plain OpenAI client and needs no API version."""
        return urlparse(self.endpoint).path.rstrip("/").endswith("/openai/v1")

    @property
    def missing(self) -> list[str]:
        required = {
            "AZURE_OPENAI_ENDPOINT": self.endpoint,
            "AZURE_OPENAI_API_KEY": self.api_key,
        }
        return [name for name, value in required.items() if not value]


class AzureProvider:
    """Azure OpenAI, single deployment.

    Building one raises RuntimeError when the endpoint or the key is missing. An
    endpoint ending /openai/v1 gets the SDK's plain OpenAI client, and any other
    endpoint gets AzureOpenAI with the API version.
    """

    def __init__(
        self, settings: Settings | None = None, ledger: SpendLedger | None = None
    ):
        self.settings = settings or Settings()
        if self.settings.missing:
            raise RuntimeError(
                f"Cannot call Azure: {', '.join(self.settings.missing)} not set. "
                "Scripted games need no Azure; only --agents does."
            )
        self.ledger = ledger or SpendLedger()
        # Why every call is refused, once a call could not be booked.
        self._refusal: str | None = None
        self._stopping = False
        if self.settings.uses_v1_api:
            # AzureOpenAI would add its own /openai/deployments/... path after
            # /openai/v1/, an address Azure answers with 404.
            self._client = openai.OpenAI(
                base_url=self.settings.endpoint,
                api_key=self.settings.api_key,
                timeout=self.settings.timeout_seconds,
                max_retries=self.settings.max_retries,
            )
        else:
            self._client = openai.AzureOpenAI(
                azure_endpoint=self.settings.endpoint,
                api_key=self.settings.api_key,
                api_version=self.settings.api_version,
                timeout=self.settings.timeout_seconds,
                max_retries=self.settings.max_retries,
            )

    def stop_calls(self) -> None:
        """Every later call raises CallsStopped and sends nothing. The live
        server calls this as it stops: it then waits for the call in flight to
        be booked, and a second call, such as the re-ask after a rejected
        reply, would be one it never books."""
        self._stopping = True

    def _payload(
        self, messages: list[Message], *, max_output_tokens: int, **kwargs
    ) -> dict:
        s = self.settings
        payload: dict = {
            "model": s.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
        }
        if s.is_reasoning_model:
            payload["max_completion_tokens"] = max_output_tokens
            if s.reasoning_effort:
                payload["reasoning_effort"] = s.reasoning_effort
        else:
            payload["max_tokens"] = max_output_tokens
            payload["temperature"] = kwargs.get("temperature", s.temperature)
        return payload

    # The limit has no default here, so MAX_OUTPUT_TOKENS in bridge.py is the
    # only one in the repo.
    def complete(
        self, messages: list[Message], *, max_output_tokens: int, **kwargs
    ) -> Completion:
        if self._refusal is not None:
            raise LedgerUnwritable(self._refusal)
        self.ledger.check()
        payload = self._payload(messages, max_output_tokens=max_output_tokens, **kwargs)
        # Checked last before sending, since check() above reads the share.
        if self._stopping:
            raise CallsStopped(CALLS_STOPPED)
        try:
            response = self._client.chat.completions.create(**payload)
        except openai.APIError as error:
            # Without a status, the class name is all that tells a timeout from
            # a dropped connection.
            raise ProviderError(
                type(error).__name__, getattr(error, "status_code", None)
            ) from error
        usage = response.usage
        prompt_tokens = getattr(usage, "prompt_tokens", 0)
        completion_tokens = getattr(usage, "completion_tokens", 0)
        try:
            self.ledger.record(prompt_tokens, completion_tokens)
        except (OSError, ValueError) as error:
            # Azure has billed this call and the ledger cannot show it, so any
            # later call would be spending that check() cannot count.
            self._refusal = (
                f"The spend ledger at {self.ledger.path} could not be written "
                f"({error}), so a call Azure billed is missing from it. No further "
                "call goes to Azure until the program starts again with a ledger "
                "it can write."
            )
            raise LedgerUnwritable(self._refusal) from error
        choice = response.choices[0]
        # Returned whatever it holds, an empty or cut reply included, because Azure
        # has billed it. unusable() says what to make of it.
        return Completion(
            text=choice.message.content or "",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=self.settings.model,
            finish_reason=choice.finish_reason or "",
        )
