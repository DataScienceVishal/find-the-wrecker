"""The adapter, the CrewAI bridge and the spend ledger, all offline.

AzureProvider is built with made-up settings and never sends a request. Its
payload is checked before anything would be sent, and where complete() runs, a
recording fake has taken the SDK client's place.
"""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

# The SDK's own classes: the clients the adapter builds, and errors for it to
# turn into ProviderError.
from openai import APITimeoutError, AzureOpenAI, NotFoundError, OpenAI
from stand_in import StandInProvider, empty_reply, in_order

from deadpan.llm.adapter import (
    AzureProvider,
    Completion,
    Message,
    ProviderError,
    ReasoningBudgetExhausted,
    Settings,
    UnusableReply,
)
from deadpan.llm.bridge import MAX_OUTPUT_TOKENS, AdapterLLM
from deadpan.llm.budget import BudgetExceeded, SpendLedger

MESSAGES = [Message("system", "You are Ada."), Message("user", "Vote.")]


def provider_for(model, ledger_path):
    settings = Settings(endpoint="https://example.invalid", api_key="test", model=model)
    return AzureProvider(settings, SpendLedger(path=ledger_path))


def recording_client(prompt_tokens=0, completion_tokens=0, raises=None):
    """Goes in AzureProvider._client. It keeps every request it is handed and
    answers each one with the same reply, in the shape the SDK returns, or
    raises `raises` instead."""
    requests = []
    reply = SimpleNamespace(
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
        ),
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content='{"vote": "skip"}'),
                finish_reason="stop",
            )
        ],
    )

    def create(**payload):
        requests.append(payload)
        if raises is not None:
            raise raises
        return reply

    completions = SimpleNamespace(create=create)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), requests


def test_a_reasoning_deployment_gets_no_temperature(tmp_path):
    payload = provider_for("gpt-5-mini", tmp_path / "ledger.json")._payload(
        MESSAGES, max_output_tokens=MAX_OUTPUT_TOKENS
    )
    assert "temperature" not in payload
    assert "max_tokens" not in payload
    assert payload["max_completion_tokens"] == MAX_OUTPUT_TOKENS
    assert payload["reasoning_effort"] == "low"


def test_an_older_deployment_gets_max_tokens_and_a_temperature(tmp_path):
    payload = provider_for("gpt-4o", tmp_path / "ledger.json")._payload(
        MESSAGES, max_output_tokens=MAX_OUTPUT_TOKENS
    )
    assert "max_completion_tokens" not in payload
    assert payload["max_tokens"] == MAX_OUTPUT_TOKENS
    assert "temperature" in payload


def test_no_request_goes_out_without_the_callers_output_limit(tmp_path):
    # The settings hold no limit to fall back on, so leaving it out is refused.
    provider = provider_for("gpt-5-mini", tmp_path / "ledger.json")
    provider._client, requests = recording_client()
    with pytest.raises(TypeError, match="max_output_tokens"):
        provider.complete(MESSAGES)
    assert requests == []


def test_a_v1_endpoint_uses_the_plain_openai_client(tmp_path):
    settings = Settings(
        endpoint="https://example.openai.azure.com/openai/v1/", api_key="test"
    )
    provider = AzureProvider(settings, SpendLedger(path=tmp_path / "ledger.json"))
    assert type(provider._client) is OpenAI
    assert (
        str(provider._client.base_url) == "https://example.openai.azure.com/openai/v1/"
    )


def test_a_bare_endpoint_uses_the_azure_client(tmp_path):
    provider = provider_for("gpt-5-mini", tmp_path / "ledger.json")
    assert isinstance(provider._client, AzureOpenAI)


def test_missing_settings_stop_before_any_call():
    with pytest.raises(RuntimeError, match="AZURE_OPENAI_API_KEY"):
        AzureProvider(Settings(endpoint="https://example.invalid", api_key=""))


def test_the_key_stays_out_of_the_settings_repr():
    settings = Settings(endpoint="https://example.invalid", api_key="secret-key-value")
    assert "secret-key-value" not in repr(settings)
    assert "https://example.invalid" in repr(settings)


def bridge(*replies):
    return AdapterLLM(model="stand-in", adapter=StandInProvider(in_order(*replies)))


def test_the_bridge_hands_back_a_good_reply():
    assert bridge('{"vote": "skip"}').call("Vote.") == '{"vote": "skip"}'


def test_the_bridge_raises_on_a_reply_with_no_visible_text():
    with pytest.raises(ReasoningBudgetExhausted):
        bridge(empty_reply()).call("Vote.")


def test_the_bridge_raises_when_the_content_filter_stops_a_reply():
    filtered = Completion(text='{"vote"', finish_reason="content_filter")
    with pytest.raises(UnusableReply, match="content filter"):
        bridge(filtered).call("Vote.")


def priced_ledger(path, **kwargs):
    return SpendLedger(
        path=path, price_input_per_m=0.25, price_output_per_m=2.00, **kwargs
    )


def test_the_ledger_books_a_call_to_the_project_and_the_total(tmp_path):
    ledger = priced_ledger(tmp_path / "ledger.json", project="deadpan")
    ledger.record(1_000, 500)
    assert ledger.project_total().calls == 1
    assert ledger.total().prompt_tokens == 1_000
    assert ledger.project_total().usd == pytest.approx(0.00125)


def test_the_project_ceiling_stops_the_next_call(tmp_path):
    ledger = priced_ledger(
        tmp_path / "ledger.json", project="deadpan", project_ceiling_usd=0.001
    )
    ledger.check()
    ledger.record(1_000, 500)
    with pytest.raises(BudgetExceeded, match="deadpan has spent"):
        ledger.check()


def test_another_project_spend_counts_against_the_shared_cap_only(tmp_path):
    path = tmp_path / "ledger.json"
    priced_ledger(path, project="catch-rate").record(1_000_000, 0)
    mine = priced_ledger(path, project="deadpan", budget_usd=0.20)
    with pytest.raises(BudgetExceeded, match="of the \\$0.20 cap"):
        mine.check()
    roomy = priced_ledger(path, project="deadpan", budget_usd=30.0)
    roomy.check()


def test_an_unpriced_ledger_counts_but_never_stops(tmp_path):
    ledger = SpendLedger(path=tmp_path / "ledger.json", project_ceiling_usd=0.0)
    ledger.record(10_000_000, 10_000_000)
    ledger.check()
    assert ledger.total().usd is None


def test_a_damaged_ledger_is_refused_rather_than_reset(tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="not one this module wrote"):
        SpendLedger(path=path).total()
    path.write_text(json.dumps({"total": {}}), encoding="utf-8")
    with pytest.raises(ValueError):
        SpendLedger(path=path).total()


def test_a_spent_ceiling_stops_the_call_before_it_is_sent(tmp_path):
    ledger = priced_ledger(
        tmp_path / "ledger.json", project="deadpan", project_ceiling_usd=0.001
    )
    ledger.record(1_000, 500)
    settings = Settings(endpoint="https://example.invalid", api_key="test")
    provider = AzureProvider(settings, ledger)
    provider._client, requests = recording_client(10, 5)
    with pytest.raises(BudgetExceeded, match="deadpan has spent"):
        provider.complete(MESSAGES, max_output_tokens=MAX_OUTPUT_TOKENS)
    assert requests == []


def test_a_call_is_booked_once_with_the_tokens_azure_reported(tmp_path):
    provider = provider_for("gpt-5-mini", tmp_path / "ledger.json")
    provider._client, requests = recording_client(1_234, 56)
    provider.complete(MESSAGES, max_output_tokens=MAX_OUTPUT_TOKENS)
    booked = provider.ledger.project_total()
    assert booked.calls == len(requests) == 1
    assert (booked.prompt_tokens, booked.completion_tokens) == (1_234, 56)


def test_after_a_call_the_ledger_could_not_book_no_call_goes_out(tmp_path):
    # A file stands where the ledger's folder should be, so record() fails
    # after Azure has answered, the way a full or read-only share would.
    (tmp_path / "share").write_text("not a folder", encoding="utf-8")
    provider = provider_for("gpt-5-mini", tmp_path / "share" / "ledger.json")
    provider._client, requests = recording_client(100, 20)
    # Raised as a BudgetExceeded, so callers stop as they would at the cap.
    for _ in range(3):
        with pytest.raises(BudgetExceeded, match="could not be written"):
            provider.complete(MESSAGES, max_output_tokens=MAX_OUTPUT_TOKENS)
    assert len(requests) == 1


def refused_by_azure():
    request = httpx.Request("POST", "https://example.invalid/chat/completions")
    response = httpx.Response(404, request=request)
    return NotFoundError("Resource not found", response=response, body=None)


def timed_out():
    request = httpx.Request("POST", "https://example.invalid/chat/completions")
    return APITimeoutError(request)


@pytest.mark.parametrize(
    ("make_error", "named", "status"),
    [(refused_by_azure, "NotFoundError", 404), (timed_out, "APITimeoutError", None)],
)
def test_a_failed_call_reaches_callers_as_a_provider_error(
    tmp_path, make_error, named, status
):
    raised = make_error()
    provider = provider_for("gpt-5-mini", tmp_path / "ledger.json")
    provider._client, _ = recording_client(raises=raised)
    with pytest.raises(ProviderError) as caught:
        provider.complete(MESSAGES, max_output_tokens=MAX_OUTPUT_TOKENS)
    assert (str(caught.value), caught.value.status_code) == (named, status)
    assert caught.value.__cause__ is raised


def test_the_wait_for_azure_comes_from_the_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60")
    monkeypatch.setenv("LLM_MAX_RETRIES", "1")
    provider = provider_for("gpt-5-mini", tmp_path / "ledger.json")
    assert (provider._client.timeout, provider._client.max_retries) == (60.0, 1)


def test_a_setting_that_is_not_a_number_is_named(monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60s")
    with pytest.raises(ValueError, match="LLM_TIMEOUT_SECONDS"):
        Settings()


# float() reads all of these without complaint, and 1e999 comes back as inf.
@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("LLM_PRICE_OUTPUT_PER_M", "nan"),
        ("LLM_PRICE_INPUT_PER_M", "-3"),
        ("LLM_BUDGET_USD", "inf"),
        ("LLM_PROJECT_CEILING_USD", "inf"),
        ("LLM_PROJECT_CEILING_USD", "1e999"),
        ("LLM_BUDGET_USD", "-1"),
    ],
)
def test_a_price_or_cap_that_would_let_spend_past_the_cap_is_refused(
    tmp_path, monkeypatch, name, raw
):
    monkeypatch.setenv(name, raw)
    with pytest.raises(ValueError, match=name):
        SpendLedger(path=tmp_path / "ledger.json")


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("LLM_TIMEOUT_SECONDS", "nan"),
        ("LLM_TIMEOUT_SECONDS", "-60"),
        ("LLM_MAX_RETRIES", "-1"),
        ("LLM_TEMPERATURE", "inf"),
    ],
)
def test_a_wait_count_or_temperature_out_of_range_is_named(monkeypatch, name, raw):
    monkeypatch.setenv(name, raw)
    with pytest.raises(ValueError, match=name):
        Settings()


def test_zero_is_still_a_setting_a_cap_or_a_count_may_hold(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    monkeypatch.setenv("LLM_PROJECT_CEILING_USD", "0")
    assert Settings().max_retries == 0
    assert SpendLedger(path=tmp_path / "ledger.json").project_ceiling_usd == 0


def test_the_cli_keeps_its_long_wait(tmp_path):
    provider = provider_for("gpt-5-mini", tmp_path / "ledger.json")
    assert (provider._client.timeout, provider._client.max_retries) == (300.0, 2)


def test_the_image_gives_each_call_a_single_attempt(tmp_path, monkeypatch):
    dockerfile = Path(__file__).parent.parent / "Dockerfile"
    image_settings = re.findall(r"\b(LLM_[A-Z_]+)=(\S+)", dockerfile.read_text())
    for name, value in image_settings:
        monkeypatch.setenv(name, value)
    provider = provider_for("gpt-5-mini", tmp_path / "ledger.json")
    assert (provider._client.timeout, provider._client.max_retries) == (60.0, 0)
