"""LLM seats, played against a stand-in for Azure. No test here makes an API call."""

import json
from functools import partial

import httpx
import openai
import pytest
from helpers import ISLAND, NAMES, SMALL_BOARD, make_state
from stand_in import StandInProvider, empty_reply, in_order, plays_safe

from deadpan.game.referee import check_statement
from deadpan.game.rules import resolve_tick, start_meeting
from deadpan.game.turns import ask
from deadpan.game.views import render, view_for
from deadpan.llm.adapter import Settings
from deadpan.llm.bridge import AdapterLLM
from deadpan.llm.budget import SpendLedger
from deadpan.main import DeadpanFlow, describe_endpoint, play_with_agents
from deadpan.players.agent import AgentPlayer, parse_reply
from deadpan.players.scripted import CannedPlayer, ScriptedPlayer


def agent(name, provider, walker=None):
    llm = AdapterLLM(model="stand-in", adapter=provider)
    return AgentPlayer(name, walker or CannedPlayer([]), llm)


def in_a_meeting():
    """Cleo rings the bell at tick 1; the meeting has started."""
    state = make_state()
    choices = {name: {"do": "wait"} for name in NAMES}
    choices["Cleo"] = {"do": "ring"}
    resolve_tick(state, SMALL_BOARD, choices)
    start_meeting(state)
    return state


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"vote": "Bram"}', {"vote": "Bram"}),
        ('```json\n{"vote": "Bram"}\n```', {"vote": "Bram"}),
        ('```\n{"vote": "Bram"}\n```', {"vote": "Bram"}),
        ("I vote for Bram.", "I vote for Bram."),
        ('["Bram"]', '["Bram"]'),
        ("", ""),
    ],
)
def test_parse_reply(text, expected):
    assert parse_reply(text) == expected


def test_walking_never_calls_the_llm():
    provider = StandInProvider(in_order())
    walker = CannedPlayer([{"do": "move", "to": "Store"}])
    player = agent("Ada", provider, walker)
    view = view_for(make_state(), SMALL_BOARD, "Ada", "act")
    assert player.take_turn(view) == {"do": "move", "to": "Store"}
    assert provider.requests == []


def test_a_statement_is_asked_with_the_seat_own_prompt_and_nothing_else():
    state = in_a_meeting()
    provider = StandInProvider(
        in_order('{"claims": [], "suspect": "Dev", "speech": ""}')
    )
    view = view_for(state, SMALL_BOARD, "Esme", "speak")
    reply = agent("Esme", provider).take_turn(view)
    assert reply == {"claims": [], "suspect": "Dev", "speech": ""}

    [messages] = provider.requests
    assert [m.role for m in messages] == ["system", "user"]
    assert messages[0].content.startswith("You are Esme, a player in Deadpan")
    assert render(view) in messages[1].content


def test_each_turn_starts_with_no_memory_of_the_last():
    state = in_a_meeting()
    provider = StandInProvider(in_order('{"vote": "skip"}', '{"vote": "Dev"}'))
    player = agent("Esme", provider)
    player.take_turn(view_for(state, SMALL_BOARD, "Esme", "vote"))
    player.take_turn(view_for(state, SMALL_BOARD, "Esme", "vote"))
    second = provider.requests[1]
    assert len(second) == 2
    assert "skip" not in "".join(m.content for m in second if m.role != "user")


def test_a_reply_that_is_not_json_gets_the_game_retry():
    state = in_a_meeting()
    provider = StandInProvider(
        in_order(
            "I think it was Dev.", '{"claims": [], "suspect": "Dev", "speech": ""}'
        )
    )
    view = view_for(state, SMALL_BOARD, "Esme", "speak")
    check = partial(check_statement, state, SMALL_BOARD, "Esme")
    reply, fell_back = ask(state, agent("Esme", provider), view, check)
    assert (reply["suspect"], fell_back) == ("Dev", False)
    assert [v.raw for v in state.violations] == ['"I think it was Dev."']
    assert "Your last reply could not be used" in provider.requests[1][-1].content


def test_an_empty_reply_is_a_violation_and_never_a_second_paid_call():
    state = in_a_meeting()
    provider = StandInProvider(in_order(empty_reply(), empty_reply()))
    view = view_for(state, SMALL_BOARD, "Esme", "speak")
    check = partial(check_statement, state, SMALL_BOARD, "Esme")
    reply, fell_back = ask(state, agent("Esme", provider), view, check)
    assert fell_back is True
    assert reply == {"claims": [], "suspect": None, "speech": ""}
    # Two calls: the first try and the game's one retry. CrewAI asks no more.
    assert len(provider.requests) == 2
    assert all("no visible text" in v.raw for v in state.violations)


def test_a_whole_game_with_agent_seats_through_the_flow():
    providers = {name: StandInProvider(plays_safe) for name in NAMES}
    players = {
        name: agent(name, providers[name], ScriptedPlayer(name, 7, ISLAND))
        for name in NAMES
    }
    flow = DeadpanFlow(board=ISLAND, players=players, suppress_flow_events=True)
    flow.kickoff(inputs={"seed": 7})
    state = flow.state

    assert state.winner is not None
    assert state.meetings
    assert state.violations == []
    # A seat taken out before a meeting never speaks, and never costs a call.
    spoke = {s.seat for meeting in state.meetings for s in meeting.statements}
    for name, provider in providers.items():
        assert bool(provider.requests) == (name in spoke), name
        for messages in provider.requests:
            assert [m.role for m in messages] == ["system", "user"]
            assert messages[0].content.startswith(f"You are {name}, a player")
            if name != state.wrecker:
                assert "the wrecker. You have taken out" not in messages[1].content


class FakeAzure:
    """Stands where AzureProvider would, settings and ledger included, but every
    reply comes from the stand-in."""

    def __init__(self, answer, ledger_path):
        self.settings = Settings(
            endpoint="https://my-resource.openai.azure.com/openai/v1/", api_key="test"
        )
        self.ledger = SpendLedger(path=ledger_path)
        self.stand_in = StandInProvider(answer)

    def complete(self, messages, **kwargs):
        return self.stand_in.complete(messages, **kwargs)


def refused(messages):
    request = httpx.Request("POST", "https://example.invalid/chat/completions")
    response = httpx.Response(404, request=request)
    return openai.NotFoundError("Resource not found", response=response, body=None)


def walkers(seed):
    return {name: ScriptedPlayer(name, seed, ISLAND) for name in NAMES}


def test_describing_the_endpoint_leaves_out_the_resource_name():
    settings = Settings(
        endpoint="https://my-resource.openai.azure.com/openai/v1/", api_key="test"
    )
    text = describe_endpoint(settings)
    assert "a host ending .openai.azure.com" in text
    assert "path '/openai/v1/'" in text
    assert "Azure's v1 API, which needs no API version" in text
    assert "my-resource" not in text


def test_a_refused_call_stops_the_game_with_a_hint_and_no_transcript(tmp_path):
    provider = FakeAzure(refused, tmp_path / "ledger.json")
    with pytest.raises(SystemExit) as stopped:
        play_with_agents(7, ISLAND, walkers(7), provider, tmp_path / "transcripts")
    message = str(stopped.value)
    assert "Azure answered 404 (NotFoundError)" in message
    assert "followed by /openai/v1/" in message
    assert not (tmp_path / "transcripts").exists()


def test_a_finished_game_keeps_its_transcript(tmp_path):
    provider = FakeAzure(plays_safe, tmp_path / "ledger.json")
    state = play_with_agents(7, ISLAND, walkers(7), provider, tmp_path / "transcripts")
    [saved] = (tmp_path / "transcripts").iterdir()
    record = json.loads(saved.read_text())
    assert record["finished"] is True
    assert record["state"]["winner"] == state.winner
    assert record["turns"]
    assert all(turn["phase"] in ("speak", "vote") for turn in record["turns"])


def test_check_azure_shows_where_calls_go_and_never_the_key(monkeypatch, capsys):
    from deadpan.main import check_azure

    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://my-resource.openai.azure.com/")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "secret-key-value")
    check_azure()
    printed = capsys.readouterr().out
    assert "a host ending .openai.azure.com, path '/'" in printed
    assert "secret-key-value" not in printed
    assert "my-resource" not in printed


def test_crewai_token_estimate_notes_are_hidden(caplog):
    import logging

    logger = logging.getLogger("crewai.llms.base_llm")
    with caplog.at_level(logging.WARNING, logger="crewai.llms.base_llm"):
        logger.warning("Using an approximate input token count for model 'gpt-5-mini'")
        logger.warning("Something else went wrong")
    assert [r.getMessage() for r in caplog.records] == ["Something else went wrong"]
