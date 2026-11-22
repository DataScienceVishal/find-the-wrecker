"""The adapter, the CrewAI bridge and the spend ledger, all offline.

AzureProvider is built with made-up settings and never sends a request; its
payload is checked before anything would be sent.
"""

import json

import pytest

# The SDK's own client classes, to check which one the adapter builds.
from openai import AzureOpenAI, OpenAI
from stand_in import StandInProvider, empty_reply, in_order

from deadpan.llm.adapter import (
    AzureProvider,
    Completion,
    Message,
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


def test_a_reasoning_deployment_gets_no_temperature(tmp_path):
    payload = provider_for("gpt-5-mini", tmp_path / "ledger.json")._payload(
        MESSAGES, max_output_tokens=MAX_OUTPUT_TOKENS
    )
    assert "temperature" not in payload
    assert "max_tokens" not in payload
    assert payload["max_completion_tokens"] == MAX_OUTPUT_TOKENS
    assert payload["reasoning_effort"] == "low"


def test_an_older_deployment_gets_max_tokens_and_a_temperature(tmp_path):
    payload = provider_for("gpt-4o", tmp_path / "ledger.json")._payload(MESSAGES)
    assert "max_completion_tokens" not in payload
    assert payload["max_tokens"] == Settings().max_output_tokens
    assert "temperature" in payload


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


def test_the_wait_for_azure_comes_from_the_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60")
    monkeypatch.setenv("LLM_MAX_RETRIES", "1")
    provider = provider_for("gpt-5-mini", tmp_path / "ledger.json")
    assert (provider._client.timeout, provider._client.max_retries) == (60.0, 1)


def test_a_setting_that_is_not_a_number_is_named(monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60s")
    with pytest.raises(ValueError, match="LLM_TIMEOUT_SECONDS"):
        Settings()


def test_the_cli_keeps_its_long_wait(tmp_path):
    provider = provider_for("gpt-5-mini", tmp_path / "ledger.json")
    assert (provider._client.timeout, provider._client.max_retries) == (300.0, 2)
