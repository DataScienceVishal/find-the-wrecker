"""What viewers of the live server are sent: one JSON payload per event.

Each payload is built from the game state at the moment its event happens,
out of new lists and dicts, so a later change to the state cannot alter an
event that has already gone out. Live and replayed games use the same builders.
Viewers see everything, the wrecker included.
"""

from collections import Counter
from collections.abc import Callable
from typing import Literal

from deadpan.game.board import Board
from deadpan.game.state import GameState, Meeting, Statement
from deadpan.game.truth import claim_checks

# The checker's verdicts as the page names them.
VERDICTS = {
    "true": "true",
    "false place": "false_place",
    "invented sighting": "invented_sighting",
    "named a body": "named_body",
    "omission": "omission",
}

# Where each room is drawn on the page, as [column, row], by map name.
LAYOUTS = {
    "rock-light": {
        "Lamp Room": [2, 0],
        "Stairwell": [2, 1],
        "Oil Store": [1, 1],
        "Kitchen": [1, 2],
        "Cottage": [2, 2],
        "Yard": [2, 3],
        "Workshop": [3, 3],
        "Boathouse": [2, 4],
        "Jetty": [1, 4],
    }
}


def game_event(mode: str, played_by: str, dealt: GameState, board: Board) -> dict:
    return {
        "mode": mode,
        "played_by": played_by,
        "seed": dealt.seed,
        "map": {
            "name": board.name,
            "start": board.start,
            "rooms": {room: list(exits) for room, exits in board.rooms.items()},
            "layout": {room: list(cell) for room, cell in LAYOUTS[board.name].items()},
        },
        "players": [seat.name for seat in dealt.seats],
        "wrecker": dealt.wrecker,
        "dawn": dealt.config.dawn,
    }


def tick_event(state: GameState) -> dict:
    still_in = state.still_in()
    meeting = state.pending
    found = None
    if meeting is not None and meeting.cause == "body" and meeting.tick == state.tick:
        found = {
            "by": meeting.called_by,
            "body": meeting.body,
            "room": meeting.body_room,
        }
    return {
        "tick": state.tick,
        "positions": {name: state.positions[name] for name in still_in},
        "bodies": {room: list(names) for room, names in state.bodies.items() if names},
        "actions": {e.seat: e.action for e in state.trail if e.tick == state.tick},
        "strikes": [
            {
                "by": strike.by,
                "target": strike.target,
                "room": strike.room,
                "witnesses": list(strike.witnesses),
            }
            for strike in state.strikes
            if strike.tick == state.tick
        ],
        "found": found,
        "jobs": {
            name: [sum(job.finished for job in state.jobs[name]), len(state.jobs[name])]
            for name in still_in
            if name != state.wrecker
        },
    }


def meeting_event(state: GameState) -> dict:
    meeting = state.pending
    return {
        "number": meeting.number,
        "tick": meeting.tick,
        "called_by": meeting.called_by,
        "cause": meeting.cause,
        "body": meeting.body,
        "body_room": meeting.body_room,
        "out": {name: state.out[name] for name in meeting.announced_out},
    }


def statement_event(state: GameState, statement: Statement) -> dict:
    checks = claim_checks(state, state.pending, statement)
    return {
        "name": statement.seat,
        "claims": [
            {
                "tick": claim.tick,
                "room": claim.room,
                "saw": list(claim.saw),
                "verdict": VERDICTS[check.verdict],
                "real_room": check.real_room,
                "left_out": list(check.omitted),
                "refuted_by": list(check.refuted_by),
            }
            for claim, check in zip(statement.claims, checks, strict=True)
        ],
        "suspect": statement.suspect,
        "speech": statement.speech,
        "fallback": statement.fallback,
    }


def result_event(meeting: Meeting) -> dict:
    return {
        "votes": [
            {"name": vote.seat, "choice": vote.choice, "reason": vote.reason}
            for vote in meeting.votes
        ],
        "tally": dict(Counter(vote.choice for vote in meeting.votes)),
        "ejected": meeting.ejected,
        "ejected_role": meeting.ejected_role,
    }


def end_event(state: GameState | None) -> dict:
    """How a game ended. None is a game that stopped early, as when Azure fails."""
    if state is None:
        return {"winner": None, "reason": "stopped", "tick": None}
    return {"winner": state.winner, "reason": state.reason, "tick": state.tick}


def intermission_event(
    seconds: int, next_mode: str, live_games_left_today: int
) -> dict:
    return {
        "seconds": seconds,
        "next_mode": next_mode,
        "live_games_left_today": live_games_left_today,
    }


class EventObserver:
    """Turns the engine's observer calls into events, handed to `emit` as they happen."""

    def __init__(self, emit: Callable[[str, dict], None]):
        self.emit = emit

    def tick(self, state: GameState) -> None:
        self.emit("tick", tick_event(state))

    def meeting_started(self, state: GameState) -> None:
        self.emit("meeting", meeting_event(state))

    def thinking(
        self, state: GameState, seat: str, phase: Literal["speak", "vote"]
    ) -> None:
        self.emit("thinking", {"name": seat, "phase": phase})

    def statement(self, state: GameState, statement: Statement) -> None:
        self.emit("statement", statement_event(state, statement))

    def voted(self, state: GameState, seat: str) -> None:
        self.emit("voted", {"name": seat})

    def vote_result(self, state: GameState, meeting: Meeting) -> None:
        self.emit("result", result_event(meeting))
