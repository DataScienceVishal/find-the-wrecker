from helpers import ISLAND, NAMES

from deadpan.game.state import GameConfig
from deadpan.game.table import ENDINGS, render_game
from deadpan.game.turns import play_game
from deadpan.players.scripted import ScriptedPlayer


def first_game_with_a_meeting():
    for seed in range(1, 50):
        players = {name: ScriptedPlayer(name, seed, ISLAND) for name in NAMES}
        state = play_game(seed, GameConfig(), ISLAND, players)
        if state.meetings:
            return state
    raise AssertionError("no game with a meeting in seeds 1 to 49")


def test_the_record_names_the_wrecker_every_meeting_and_the_ending():
    state = first_game_with_a_meeting()
    lines = render_game(state, ISLAND).splitlines()
    assert lines[0] == (
        f"Deadpan, seed {state.seed}, map rock-light. The wrecker is {state.wrecker}."
    )
    for meeting in state.meetings:
        assert any(
            line.startswith(f"Meeting {meeting.number} at tick {meeting.tick}")
            for line in lines
        )
    assert ENDINGS[state.reason] in lines[-1]


def test_every_strike_is_in_the_record():
    state = first_game_with_a_meeting()
    text = render_game(state, ISLAND)
    for strike in state.strikes:
        assert f"{strike.by} took out {strike.target} in the {strike.room}" in text
