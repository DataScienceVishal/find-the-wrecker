"""Whole games, through the CrewAI Flow and without it."""

import random

from helpers import ISLAND, NAMES, RecordingPlayer

from deadpan.game.state import GameConfig, GameState
from deadpan.game.table import render_game
from deadpan.game.turns import play_game
from deadpan.main import DeadpanFlow, play_scripted_game
from deadpan.players.scripted import CannedPlayer, ScriptedPlayer


def scripted(seed):
    return {name: ScriptedPlayer(name, seed, ISLAND) for name in NAMES}


def run_flow(seed, players):
    flow = DeadpanFlow(board=ISLAND, players=players, suppress_flow_events=True)
    flow.kickoff(inputs={"seed": seed})
    return flow.state


def test_the_same_seed_plays_the_same_game_through_the_flow():
    first = run_flow(7, scripted(7)).model_dump_json(exclude={"id"})
    second = run_flow(7, scripted(7)).model_dump_json(exclude={"id"})
    assert first == second


def test_the_flow_and_play_game_play_the_same_game():
    # CrewAI wraps the state in a subclass that adds `id`; nothing else differs.
    for seed in (7, 8, 9, 10):
        through_flow = run_flow(seed, scripted(seed))
        assert isinstance(through_flow, GameState)
        without_flow = play_game(seed, GameConfig(), ISLAND, scripted(seed))
        assert through_flow.model_dump(exclude={"id"}) == without_flow.model_dump()


def test_a_shuffled_game_through_the_flow_is_the_game_play_game_plays():
    config = GameConfig(shuffle_names=True)
    for seed in (101, 102):
        through_flow = play_scripted_game(
            seed, ISLAND, scripted(seed), None, config=config
        )
        assert through_flow.config.shuffle_names
        without_flow = play_game(seed, config, ISLAND, scripted(seed))
        assert through_flow.model_dump(exclude={"id"}) == without_flow.model_dump()


def test_a_game_started_without_a_config_keeps_the_listed_order():
    # kickoff and the server's live games start their games this way.
    state = play_scripted_game(101, ISLAND, scripted(101), None)
    assert [seat.name for seat in state.seats] == NAMES
    assert not state.config.shuffle_names


def test_the_flow_prints_the_record_of_the_game(capsys):
    state = run_flow(7, scripted(7))
    assert capsys.readouterr().out == render_game(state, ISLAND) + "\n"


def test_every_ending_turns_up_over_200_seeds():
    endings = set()
    for seed in range(1, 201):
        state = play_game(seed, GameConfig(), ISLAND, scripted(seed))
        assert state.winner is not None
        assert state.tick <= state.config.dawn
        endings.add(state.reason)
    assert {"sent ashore", "jobs", "parity"} <= endings


def test_players_who_only_wait_reach_dawn():
    players = {name: CannedPlayer([]) for name in NAMES}
    state = play_game(7, GameConfig(), ISLAND, players)
    assert (state.tick, state.winner, state.reason) == (40, "keepers", "dawn")


def test_an_invalid_action_and_its_fallback_stay_in_the_record():
    players = {name: CannedPlayer([]) for name in NAMES}
    players["Ada"] = CannedPlayer([{"do": "fly"}, {"do": "fly"}])
    state = play_game(7, GameConfig(), ISLAND, players)
    assert [(v.seat, v.phase, v.fell_back) for v in state.violations] == [
        ("Ada", "act", False),
        ("Ada", "act", True),
    ]


def test_no_view_in_30_whole_games_leaks():
    for seed in range(1, 31):
        players = {
            name: RecordingPlayer(ScriptedPlayer(name, seed, ISLAND)) for name in NAMES
        }
        play_game(seed, GameConfig(), ISLAND, players)
        for name, player in players.items():
            for view in player.views:
                if view.role == "keeper":
                    assert view.my_strikes == []
                    assert view.cover == []
                    assert view.ready_at is None
                assert all(s.seat == name for s in view.seen)
                assert all(name in s.witnesses for s in view.witnessed)
                announced = {n for m in view.meetings for n in m.announced_out}
                announced |= {m.ejected for m in view.meetings if m.ejected}
                if view.meeting_now is not None:
                    announced |= set(view.meeting_now.announced_out)
                    assert view.meeting_now.votes == []
                assert set(view.known_out) <= announced


def test_a_whole_game_never_touches_the_global_random():
    before = random.getstate()
    play_game(7, GameConfig(), ISLAND, scripted(7))
    assert random.getstate() == before
