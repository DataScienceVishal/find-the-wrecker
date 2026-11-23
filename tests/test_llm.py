"""The adapter, the CrewAI bridge and the spend ledger, all offline.

AzureProvider is built with made-up settings, and no request leaves the
process. Where complete() runs, either a recording fake has taken the SDK
client's place, or the SDK's own client builds each request and hands it to
httpx.MockTransport, which answers in place of Azure, so a test can read the
address, the body and the timeout the SDK would send.
"""

import functools
import json
import re
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
import pytest

# The SDK's own errors, for the adapter to turn into ProviderError.
from openai import APITimeoutError, NotFoundError
from stand_in import StandInProvider, empty_reply, in_order

from deadpan.llm.adapter import (
    AzureProvider,
    Completion,
    LedgerUnwritable,
    Message,
    ProviderError,
    ReasoningBudgetExhausted,
    Settings,
    UnusableReply,
)
from deadpan.llm.bridge import MAX_OUTPUT_TOKENS, AdapterLLM
from deadpan.llm.budget import BudgetExceeded, SpendLedger
from deadpan.llm.jsonfile import write_json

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


# A chat completion as Azure returns it, holding a vote.
VOTE = {
    "id": "chatcmpl-test",
    "object": "chat.completion",
    "created": 0,
    "model": "gpt-5-mini",
    "choices": [
        {
            "index": 0,
            "finish_reason": "stop",
            "message": {"role": "assistant", "content": '{"vote": "skip"}'},
        }
    ],
    "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
}


def on_the_wire(monkeypatch, ledger_path, answer=None, **settings):
    """An AzureProvider whose SDK client sends through httpx.MockTransport,
    and the list of requests it has sent. `answer` makes each response, and
    by default every request gets VOTE."""
    sent = []

    def handle(request):
        sent.append(request)
        return answer(request) if answer else httpx.Response(200, json=VOTE)

    client = httpx.Client(transport=httpx.MockTransport(handle))
    for name in ("OpenAI", "AzureOpenAI"):
        built = functools.partial(getattr(openai, name), http_client=client)
        monkeypatch.setattr(openai, name, built)
    settings = Settings(**{"api_key": "test", **settings})
    return AzureProvider(settings, SpendLedger(path=ledger_path)), sent


@pytest.mark.parametrize(
    ("endpoint", "url"),
    [
        (
            "https://example.openai.azure.com/openai/v1/",
            "https://example.openai.azure.com/openai/v1/chat/completions",
        ),
        (
            "https://example.openai.azure.com",
            (
                "https://example.openai.azure.com/openai/deployments/gpt-5-mini"
                "/chat/completions?api-version=2024-10-21"
            ),
        ),
    ],
    ids=["v1-endpoint", "bare-endpoint"],
)
def test_a_request_goes_to_the_address_its_endpoint_calls_for(
    tmp_path, monkeypatch, endpoint, url
):
    provider, sent = on_the_wire(
        monkeypatch, tmp_path / "ledger.json", endpoint=endpoint
    )
    provider.complete(MESSAGES, max_output_tokens=MAX_OUTPUT_TOKENS)
    [request] = sent
    body = json.loads(request.content)
    assert (request.method, str(request.url)) == ("POST", url)
    assert "temperature" not in body
    assert body["max_completion_tokens"] == MAX_OUTPUT_TOKENS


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


@pytest.mark.parametrize(
    "book",
    [
        {"total": {}, "projects": {}},
        {"total": {"calls": 1}, "projects": []},
        {
            "total": {"calls": 1, "prompt_tokens": 9, "completion_tokens": 2},
            "projects": {"deadpan": {"calls": 1, "completion_tokens": 2}},
        },
        {
            "total": {"calls": 1, "prompt_tokens": "9", "completion_tokens": 2},
            "projects": {},
        },
        {
            "total": {"calls": 1, "prompt_tokens": -9, "completion_tokens": 2},
            "projects": {},
        },
    ],
    ids=["no-counts", "projects-a-list", "project-lacks-one", "a-string", "negative"],
)
def test_a_ledger_whose_counts_are_damaged_is_refused_like_a_cut_one(tmp_path, book):
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(book), encoding="utf-8")
    ledger = priced_ledger(path, project="deadpan")
    for read in (ledger.check, ledger.total, ledger.project_total):
        with pytest.raises(ValueError, match="not one this module wrote"):
            read()


def test_a_ledger_that_must_exist_neither_reads_nor_books_without_its_file(tmp_path):
    ledger = priced_ledger(tmp_path / "ledger.json", missing_ok=False)
    for use in (ledger.check, ledger.total, lambda: ledger.record(10, 5)):
        with pytest.raises(FileNotFoundError, match="no spend ledger"):
            use()
    # Read as empty, a ledger that vanished would be written back holding
    # only the call just booked.
    assert list(tmp_path.iterdir()) == []


def test_creating_a_ledger_writes_an_empty_one_and_never_replaces_one(tmp_path):
    ledger = priced_ledger(tmp_path / "ledger.json", missing_ok=False)
    ledger.create()
    assert ledger.total().calls == 0
    ledger.record(1_000, 500)
    with pytest.raises(FileExistsError, match="already a spend ledger"):
        ledger.create()
    assert ledger.total().calls == 1


def test_creating_a_ledger_refuses_beside_a_part_file(tmp_path):
    (tmp_path / ".ledger.json.x1y2.part").write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError, match=r"\.ledger\.json\.x1y2\.part"):
        SpendLedger(path=tmp_path / "ledger.json", missing_ok=False).create()
    assert not (tmp_path / "ledger.json").exists()


def test_a_rename_that_fails_leaves_the_part_file_holding_the_write(
    tmp_path, monkeypatch
):
    # On an SMB share a refused rename can take the target away first, and
    # then the .part is the only copy of the ledger left.
    def refused(source, target):
        raise PermissionError("the share refused the rename")

    monkeypatch.setattr("deadpan.llm.jsonfile.os.replace", refused)
    with pytest.raises(PermissionError):
        write_json(tmp_path / "ledger.json", {"calls": 3})
    [part] = tmp_path.glob(".ledger.json.*.part")
    assert json.loads(part.read_text(encoding="utf-8")) == {"calls": 3}


def test_a_write_that_fails_removes_its_part_file(tmp_path):
    with pytest.raises(TypeError):
        write_json(tmp_path / "ledger.json", {"calls": object()})
    assert list(tmp_path.iterdir()) == []


def test_no_call_goes_out_without_the_ledger_file(tmp_path):
    settings = Settings(endpoint="https://example.invalid", api_key="test")
    ledger = priced_ledger(tmp_path / "ledger.json", missing_ok=False)
    provider = AzureProvider(settings, ledger)
    provider._client, requests = recording_client(10, 5)
    with pytest.raises(FileNotFoundError):
        provider.complete(MESSAGES, max_output_tokens=MAX_OUTPUT_TOKENS)
    assert requests == []


def test_a_ledger_gone_by_the_time_a_reply_is_booked_stops_every_call(tmp_path):
    path = tmp_path / "ledger.json"
    ledger = priced_ledger(path, missing_ok=False)
    ledger.create()
    settings = Settings(endpoint="https://example.invalid", api_key="test")
    provider = AzureProvider(settings, ledger)
    client, requests = recording_client(10, 5)
    answer = client.chat.completions.create

    def vanishing(**payload):
        # The file goes while the call is out, as in an SMB rename's gap.
        path.unlink()
        return answer(**payload)

    client.chat.completions.create = vanishing
    provider._client = client
    with pytest.raises(LedgerUnwritable):
        provider.complete(MESSAGES, max_output_tokens=MAX_OUTPUT_TOKENS)
    assert not path.exists()
    assert len(requests) == 1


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


def busy(request):
    # Azure's answer while it limits the rate. The SDK retries it, and this
    # header makes it retry at once rather than back off for seconds.
    return httpx.Response(
        429, headers={"retry-after-ms": "1"}, json={"error": {"message": "busy"}}
    )


def tries_and_wait(monkeypatch, ledger_path):
    """How many requests one call sends while Azure stays busy, and how long
    the SDK gives each one to answer."""
    provider, sent = on_the_wire(
        monkeypatch, ledger_path, busy, endpoint="https://example.invalid/openai/v1/"
    )
    with pytest.raises(ProviderError, match="RateLimitError"):
        provider.complete(MESSAGES, max_output_tokens=MAX_OUTPUT_TOKENS)
    return len(sent), sent[0].extensions["timeout"]["read"]


def test_the_wait_for_azure_comes_from_the_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "60")
    monkeypatch.setenv("LLM_MAX_RETRIES", "1")
    assert tries_and_wait(monkeypatch, tmp_path / "ledger.json") == (2, 60)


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


def test_the_cli_keeps_its_long_wait(tmp_path, monkeypatch):
    assert tries_and_wait(monkeypatch, tmp_path / "ledger.json") == (3, 300)


def test_the_image_gives_each_call_a_single_attempt(tmp_path, monkeypatch):
    dockerfile = Path(__file__).parent.parent / "Dockerfile"
    image_settings = re.findall(r"\b(LLM_[A-Z_]+)=(\S+)", dockerfile.read_text())
    for name, value in image_settings:
        monkeypatch.setenv(name, value)
    assert tries_and_wait(monkeypatch, tmp_path / "ledger.json") == (1, 60)
