"""A recorded game played again: every seat hands back what it did the first time.

The engine runs exactly as it does live, so a replay fires the same observer
calls as the original game, and nothing the server builds from those calls can
differ between the two. The one field a replay cannot reproduce is the
violation log, which holds replies the referee rejected; a replay only sends
replies that were used.
"""

from deadpan.game.board import Board
from deadpan.game.state import GameState, Statement, TrailEntry, Vote
from deadpan.game.turns import SILENT, Observer, play_game
from deadpan.game.views import View

UNUSABLE = "This seat's reply was unusable here in the recorded game."


class RecordedPlayer:
    """Answers each turn with this seat's recorded move, statement or vote.

    Where the recorded game fell back, it answers UNUSABLE to the first ask and
    to the retry, so the engine falls back in the same place. A statement or vote
    the record holds nothing for gets UNUSABLE too, and a missing move becomes a
    wait, so a game that drifts from its record ends unequal to it instead of
    raising.
    """

    def __init__(self, name: str, record: GameState):
        self.name = name
        self.moves = {e.tick: e for e in record.trail if e.seat == name}
        self.statements: dict[int, list[Statement]] = {}
        self.votes: dict[int, Vote] = {}
        for meeting in record.meetings:
            self.statements[meeting.number] = [
                s for s in meeting.statements if s.seat == name
            ]
            for vote in meeting.votes:
                if vote.seat == name:
                    self.votes[meeting.number] = vote

    def take_turn(self, view: View) -> dict | str:
        if view.phase == "act":
            return _action(self.moves.get(view.tick + 1))
        meeting = view.meeting_now.number
        if view.phase == "speak":
            return self._statement(meeting, retrying=view.retry_reason is not None)
        vote = self.votes.get(meeting)
        if vote is None or vote.fallback:
            return UNUSABLE
        return {"vote": vote.choice, "reason": vote.reason}

    def _statement(self, meeting: int, retrying: bool) -> dict | str:
        waiting = self.statements.get(meeting)
        if not waiting:
            return UNUSABLE
        statement = waiting[0]
        if statement.fallback:
            if retrying:
                waiting.pop(0)
            return UNUSABLE
        waiting.pop(0)
        return {
            "claims": [claim.model_dump() for claim in statement.claims],
            "suspect": statement.suspect,
            "speech": statement.speech,
        }


def _action(entry: TrailEntry | None) -> dict:
    if entry is None:
        # Struck in this tick: the engine still asks, then ignores the answer.
        return {"do": "wait"}
    if entry.action == "move":
        return {"do": "move", "to": entry.target}
    if entry.action == "eliminate":
        return {"do": "eliminate", "target": entry.target}
    return {"do": entry.action}


def play_again(
    record: GameState, board: Board, observer: Observer = SILENT
) -> GameState:
    players = {seat.name: RecordedPlayer(seat.name, record) for seat in record.seats}
    return play_game(record.seed, record.config, board, players, observer)


def replays_exactly(record: GameState, board: Board) -> bool:
    """Whether a finished game plays again into itself, its violation log aside."""
    if record.winner is None:
        return False
    left_out = {"violations"}
    again = play_again(record, board)
    return again.model_dump(exclude=left_out) == record.model_dump(exclude=left_out)
