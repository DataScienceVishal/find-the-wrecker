"""A stand-in for Azure in the tests: it answers from a function of the prompt,
and keeps every prompt it was sent, so tests can read the real prompts.

Its token counts are made up, one per four characters. They are not what
Azure would bill.
"""

import httpx

# refused() builds the SDK's own 404 error, the one AzureProvider would raise.
import openai

from deadpan.llm.adapter import Completion, Message, Settings


class StandInProvider:
    def __init__(self, answer):
        self.answer = answer
        self.requests: list[list[Message]] = []

    def complete(self, messages: list[Message], **kwargs) -> Completion:
        self.requests.append(list(messages))
        reply = self.answer(messages)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, Completion):
            return reply
        return Completion(
            text=reply,
            prompt_tokens=sum(len(m.content) for m in messages) // 4,
            completion_tokens=len(reply) // 4,
            model="stand-in",
            finish_reason="stop",
        )


def in_order(*replies):
    """Hands back the given replies one per call."""
    queue = list(replies)

    def answer(messages):
        if not queue:
            raise AssertionError("the stand-in has no reply left")
        return queue.pop(0)

    return answer


def plays_safe(messages):
    """A legal reply to any meeting prompt: an empty statement, or a skip."""
    if '"claims"' in messages[-1].content:
        return '{"claims": [], "suspect": null, "speech": "I saw nothing useful."}'
    return '{"vote": "skip", "reason": "not enough to go on"}'


def empty_reply():
    """What Azure returns when hidden reasoning used up the whole allowance."""
    return Completion(
        text="",
        prompt_tokens=1_000,
        completion_tokens=2_000,
        model="stand-in",
        finish_reason="length",
    )


class FakeAzure:
    """Stands where AzureProvider would, settings and ledger included, but every
    reply comes from the stand-in."""

    def __init__(self, answer, ledger):
        self.settings = Settings(
            endpoint="https://my-resource.openai.azure.com/openai/v1/", api_key="test"
        )
        self.ledger = ledger
        self.stand_in = StandInProvider(answer)

    def complete(self, messages, **kwargs):
        return self.stand_in.complete(messages, **kwargs)


def refused(messages):
    """What Azure raises for a deployment or path it does not have."""
    request = httpx.Request("POST", "https://example.invalid/chat/completions")
    response = httpx.Response(404, request=request)
    return openai.NotFoundError("Resource not found", response=response, body=None)
