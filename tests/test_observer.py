"""The observer hooks: what they report, in what order, and that watching changes nothing."""

from helpers import ISLAND, NAMES

from deadpan.game.state import GameConfig
from deadpan.game.turns import play_game
from deadpan.main import DeadpanFlow
from deadpan.players.scripted import ScriptedPlayer


class Log:
    """Notes every hook call, in order."""

    def __init__(self):
        self.calls = []

    def tick(self, state):
        self.calls.append(("tick", state.tick))

    def meeting_started(self, state):
        self.calls.append(("meeting", state.pending.number))

    def thinking(self, state, seat, phase):
        self.calls.append(("thinking", seat, phase))

    def statement(self, state, statement):
        self.calls.append(("statement", statement.seat))

    def voted(self, state, seat):
        self.calls.append(("voted", seat))

    def vote_result(self, state, meeting):
        self.calls.append(("result", meeting.number, meeting.ejected))


def scripted(seed):
    return {name: ScriptedPlayer(name, seed, ISLAND) for name in NAMES}


def watched(seed):
    log = Log()
    state = play_game(seed, GameConfig(), ISLAND, scripted(seed), log)
    return state, log.calls


def test_every_tick_is_reported_once_in_order():
    state, calls = watched(7)
    ticks = [call[1] for call in calls if call[0] == "tick"]
    assert ticks == list(range(1, state.tick + 1))


def test_a_meeting_is_reported_turn_by_turn():
    state, calls = watched(7)
    assert state.meetings
    for meeting in state.meetings:
        start = calls.index(("meeting", meeting.number))
        expected = [
            call
            for s in meeting.statements
            for call in (("thinking", s.seat, "speak"), ("statement", s.seat))
        ]
        expected += [
            call
            for v in meeting.votes
            for call in (("thinking", v.seat, "vote"), ("voted", v.seat))
        ]
        expected.append(("result", meeting.number, meeting.ejected))
        assert calls[start + 1 : start + 1 + len(expected)] == expected


def test_watching_a_game_changes_nothing():
    for seed in (7, 8, 9, 10):
        unwatched = play_game(seed, GameConfig(), ISLAND, scripted(seed))
        assert watched(seed)[0].model_dump() == unwatched.model_dump()


def test_the_flow_reports_what_play_game_reports():
    log = Log()
    flow = DeadpanFlow(
        board=ISLAND, players=scripted(7), observer=log, suppress_flow_events=True
    )
    flow.kickoff(inputs={"seed": 7})
    assert log.calls == watched(7)[1]
