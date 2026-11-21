from functools import partial

from helpers import ISLAND, NAMES, SMALL_BOARD, RecordingPlayer, make_state

from deadpan.game.referee import check_action
from deadpan.game.rules import resolve_tick
from deadpan.game.state import GameConfig
from deadpan.game.turns import ask, play_game, play_until_meeting, run_meeting
from deadpan.game.views import view_for
from deadpan.players.scripted import CannedPlayer, RandomPlayer, ScriptedPlayer


def ada_asked(replies):
    """Ask Ada for an action, with real referee checks, from canned replies."""
    state = make_state()
    player = RecordingPlayer(CannedPlayer(replies))
    view = view_for(state, SMALL_BOARD, "Ada", "act")
    reply = ask(state, player, view, partial(check_action, state, SMALL_BOARD, "Ada"))
    return state, player, reply


def test_a_valid_first_reply_is_used_with_no_violation():
    state, _, reply = ada_asked([{"do": "move", "to": "Store"}])
    assert reply == ({"do": "move", "to": "Store"}, False)
    assert state.violations == []


def test_a_bad_reply_gets_one_retry_with_the_reason():
    state, player, reply = ada_asked(
        [{"do": "move", "to": "Tower"}, {"do": "move", "to": "Store"}]
    )
    assert reply == ({"do": "move", "to": "Store"}, False)
    assert len(state.violations) == 1
    assert state.violations[0].fell_back is False
    assert player.views[1].retry_reason == "Tower is not next to Hall."


def test_two_bad_replies_fall_back_and_both_are_recorded():
    state, _, reply = ada_asked([{"to": "Store"}, "move to Store"])
    assert reply == ({"do": "wait"}, True)
    assert [v.fell_back for v in state.violations] == [False, True]
    assert state.violations[1].raw == '"move to Store"'


def recorders(**replies):
    return {
        name: RecordingPlayer(CannedPlayer(replies.get(name, []))) for name in NAMES
    }


def test_every_player_sees_the_same_tick_before_anything_moves():
    state = make_state()
    players = recorders()
    play_until_meeting(state, SMALL_BOARD, players)
    assert (state.winner, state.reason) == ("keepers", "dawn")
    for tick in range(state.tick):
        views = [v for p in players.values() for v in p.views if v.tick == tick]
        assert len(views) == len(NAMES)


def test_the_loop_stops_when_a_meeting_is_called():
    state = make_state()
    play_until_meeting(state, SMALL_BOARD, recorders(Cleo=[{"do": "ring"}]))
    assert state.tick == 1
    assert state.pending.called_by == "Cleo"


def test_a_meeting_shows_earlier_statements_but_never_votes():
    state = make_state()
    resolve_tick(
        state,
        SMALL_BOARD,
        {name: {"do": "ring"} if name == "Cleo" else {"do": "wait"} for name in NAMES},
    )
    players = recorders(
        Cleo=[{"claims": [], "suspect": "Dev", "speech": ""}],
    )
    run_meeting(state, SMALL_BOARD, players)

    second_speaker = players["Dev"].views[0]
    assert second_speaker.phase == "speak"
    assert [s.seat for s in second_speaker.meeting_now.statements] == ["Cleo"]
    vote_views = [v for p in players.values() for v in p.views if v.phase == "vote"]
    assert len(vote_views) == len(NAMES)
    assert all(v.meeting_now.votes == [] for v in vote_views)
    assert len(state.meetings[0].votes) == len(NAMES)
    assert state.pending is None


def test_scripted_players_never_break_a_rule():
    for seed in range(1, 51):
        players = {name: ScriptedPlayer(name, seed, ISLAND) for name in NAMES}
        state = play_game(seed, GameConfig(), ISLAND, players)
        assert state.violations == [], seed


def test_random_players_never_break_a_rule():
    for seed in range(1, 21):
        players = {name: RandomPlayer(name, seed) for name in NAMES}
        state = play_game(seed, GameConfig(), ISLAND, players)
        assert state.violations == [], seed
