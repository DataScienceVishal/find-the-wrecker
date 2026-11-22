"""The only module that talks to players during a game.

It builds each player's view, asks for a reply, has the referee judge it, and
applies the one-retry rule. The rules themselves are in rules.py.
"""

import copy
import json
from collections.abc import Callable
from functools import partial
from typing import Literal, Protocol

from deadpan.game.board import Board
from deadpan.game.referee import check_action, check_statement, check_vote
from deadpan.game.rules import (
    deal,
    end_meeting,
    resolve_tick,
    speaking_order,
    start_meeting,
)
from deadpan.game.state import (
    GameConfig,
    GameState,
    Meeting,
    Statement,
    Violation,
    Vote,
)
from deadpan.game.views import View, view_for
from deadpan.players.base import Player

FALLBACKS = {
    "act": {"do": "wait"},
    "speak": {"claims": [], "suspect": None, "speech": ""},
    "vote": {"vote": "skip", "reason": ""},
}

Check = Callable[[object], tuple[dict | None, str | None]]


class Observer(Protocol):
    """Follows a game as it is played, without any say in it.

    The live server turns these calls into the events viewers see. A replayed
    game goes through the same functions, so it makes the same calls.
    """

    def tick(self, state: GameState) -> None: ...

    def meeting_started(self, state: GameState) -> None: ...

    def thinking(
        self, state: GameState, seat: str, phase: Literal["speak", "vote"]
    ) -> None: ...

    def statement(self, state: GameState, statement: Statement) -> None: ...

    def voted(self, state: GameState, seat: str) -> None: ...

    def vote_result(self, state: GameState, meeting: Meeting) -> None: ...


class _Silent:
    """The observer of a game nobody is watching."""

    def tick(self, state: GameState) -> None:
        pass

    def meeting_started(self, state: GameState) -> None:
        pass

    def thinking(
        self, state: GameState, seat: str, phase: Literal["speak", "vote"]
    ) -> None:
        pass

    def statement(self, state: GameState, statement: Statement) -> None:
        pass

    def voted(self, state: GameState, seat: str) -> None:
        pass

    def vote_result(self, state: GameState, meeting: Meeting) -> None:
        pass


SILENT = _Silent()


def ask(
    state: GameState, player: Player, view: View, check: Check
) -> tuple[dict, bool]:
    """A checked reply, and whether it is the fallback after two bad replies."""
    reply = player.take_turn(view)
    clean, reason = check(reply)
    if clean is not None:
        return clean, False
    _record_violation(state, view, reply, reason, fell_back=False)

    reply = player.take_turn(view.model_copy(update={"retry_reason": reason}))
    clean, reason = check(reply)
    if clean is not None:
        return clean, False
    _record_violation(state, view, reply, reason, fell_back=True)
    return copy.deepcopy(FALLBACKS[view.phase]), True


def _record_violation(
    state: GameState, view: View, reply: object, reason: str, fell_back: bool
) -> None:
    state.violations.append(
        Violation(
            seat=view.seat,
            phase=view.phase,
            tick=view.tick,
            raw=json.dumps(reply, default=str),
            reason=reason,
            fell_back=fell_back,
        )
    )


def play_until_meeting(
    state: GameState,
    board: Board,
    players: dict[str, Player],
    observer: Observer = SILENT,
) -> None:
    while state.winner is None and state.pending is None:
        # Every view is built before any reply is applied, so nobody's
        # choice can depend on another player's choice in the same tick.
        views = {name: view_for(state, board, name, "act") for name in state.still_in()}
        actions = {}
        for name, view in views.items():
            check = partial(check_action, state, board, name)
            actions[name], _ = ask(state, players[name], view, check)
        resolve_tick(state, board, actions)
        observer.tick(state)


def run_meeting(
    state: GameState,
    board: Board,
    players: dict[str, Player],
    observer: Observer = SILENT,
) -> None:
    start_meeting(state)
    meeting = state.pending
    observer.meeting_started(state)
    for round_number in range(1, state.config.discussion_rounds + 1):
        for name in speaking_order(state):
            view = view_for(state, board, name, "speak")
            check = partial(check_statement, state, board, name)
            observer.thinking(state, name, "speak")
            reply, fell_back = ask(state, players[name], view, check)
            statement = Statement(
                seat=name, round=round_number, fallback=fell_back, **reply
            )
            meeting.statements.append(statement)
            observer.statement(state, statement)

    views = {name: view_for(state, board, name, "vote") for name in state.still_in()}
    votes = []
    for name, view in views.items():
        observer.thinking(state, name, "vote")
        reply, fell_back = ask(
            state, players[name], view, partial(check_vote, state, name)
        )
        votes.append(
            Vote(
                seat=name,
                choice=reply["vote"],
                reason=reply["reason"],
                fallback=fell_back,
            )
        )
        observer.voted(state, name)
    # Added together, after everyone has voted, so no vote can see another.
    meeting.votes.extend(votes)
    end_meeting(state, board)
    observer.vote_result(state, meeting)


def play_game(
    seed: int,
    config: GameConfig,
    board: Board,
    players: dict[str, Player],
    observer: Observer = SILENT,
) -> GameState:
    """A whole game without the Flow. The Flow in main.py runs the same steps."""
    state = deal(seed, config, board)
    while state.winner is None:
        play_until_meeting(state, board, players, observer)
        if state.pending is not None:
            run_meeting(state, board, players, observer)
    return state
