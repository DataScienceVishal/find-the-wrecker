"""Checks a player's raw reply against the rules before it can touch the game.

Each check returns (clean, None) when the reply is allowed, where `clean` has
every name in its canonical spelling, or (None, reason) when it is not. The
reason is shown to the player on its one retry, so it is a full sentence.

The referee checks form, never truth. A claim about where someone was is
allowed even when it is a lie; catching lies is the other players' job.
"""

from collections.abc import Iterable

from deadpan.game.board import Board, exits
from deadpan.game.state import GameState

MAX_CLAIMS = 3
MAX_SPEECH_WORDS = 40
MAX_REASON_WORDS = 20

Checked = tuple[dict | None, str | None]


def _match(name: object, options: Iterable[str]) -> str | None:
    if not isinstance(name, str):
        return None
    wanted = name.strip().lower()
    for option in options:
        if option.lower() == wanted:
            return option
    return None


def _names(state: GameState) -> list[str]:
    return [seat.name for seat in state.seats]


def check_action(state: GameState, board: Board, seat: str, reply: object) -> Checked:
    if not isinstance(reply, dict) or "do" not in reply:
        return None, 'The reply needs a "do" field.'
    here = state.positions[seat]
    do = str(reply["do"]).strip().lower()

    if do == "move":
        room = _match(reply.get("to"), board.rooms)
        if room is None:
            return None, f"There is no room called {reply.get('to')}."
        if room not in exits(board, here):
            return None, f"{room} is not next to {here}."
        return {"do": "move", "to": room}, None
    if do == "work":
        if state.unfinished_job(seat, here) is None:
            return None, f"You have no unfinished job in {here}."
        return {"do": "work"}, None
    if do == "wait":
        return {"do": "wait"}, None
    if do == "ring":
        if here != board.start:
            return None, f"The bell is in {board.start}."
        if seat in state.bells_rung:
            return None, "You have already rung the bell."
        return {"do": "ring"}, None
    if do == "eliminate":
        return _check_strike(state, seat, here, reply.get("target"))
    return None, f"{reply['do']} is not an action."


def _check_strike(state: GameState, seat: str, here: str, target: object) -> Checked:
    if state.role_of(seat) != "wrecker":
        return None, "Only the wrecker can take a player out."
    # An action chosen now happens in the next tick, hence the + 1.
    if state.tick + 1 < state.ready_at:
        return None, f"You can strike from tick {state.ready_at}."
    name = _match(target, _names(state))
    if name is None:
        return None, f"There is no player called {target}."
    if name == seat:
        return None, "You cannot take yourself out."
    if name in state.out:
        return None, f"{name} is already out."
    if state.positions[name] != here:
        return None, f"{name} is not in {here}."
    return {"do": "eliminate", "target": name}, None


def check_statement(
    state: GameState, board: Board, seat: str, reply: object
) -> Checked:
    if not isinstance(reply, dict) or "claims" not in reply:
        return None, 'The reply needs a "claims" list, even an empty one.'
    claims = reply["claims"]
    if not isinstance(claims, list):
        return None, "claims must be a list."
    if len(claims) > MAX_CLAIMS:
        return None, f"Make at most {MAX_CLAIMS} claims."

    first, last = state.last_meeting_tick() + 1, state.tick
    clean_claims = []
    for claim in claims:
        if not isinstance(claim, dict):
            return None, "Each claim must be an object with tick, room and saw."
        tick = claim.get("tick")
        if type(tick) is not int or not first <= tick <= last:
            return None, f"Claims are about ticks {first} to {last}."
        room = _match(claim.get("room"), board.rooms)
        if room is None:
            return None, f"There is no room called {claim.get('room')}."
        saw = claim.get("saw", [])
        if not isinstance(saw, list):
            return None, "saw must be a list of names."
        seen = []
        for name in saw:
            player = _match(name, _names(state))
            if player is None:
                return None, f"There is no player called {name}."
            if player == seat:
                return None, "You cannot see yourself."
            seen.append(player)
        clean_claims.append({"tick": tick, "room": room, "saw": seen})

    suspect = reply.get("suspect")
    if suspect is not None:
        player = _match(suspect, _names(state))
        if player is None:
            return None, f"There is no player called {suspect}."
        if player == seat:
            return None, "You cannot suspect yourself."
        if player in state.out:
            return None, f"{player} is out of the game."
        suspect = player

    speech = reply.get("speech", "")
    if not isinstance(speech, str):
        return None, "speech must be text."
    if len(speech.split()) > MAX_SPEECH_WORDS:
        return None, f"Say at most {MAX_SPEECH_WORDS} words."
    return {"claims": clean_claims, "suspect": suspect, "speech": speech}, None


def check_vote(state: GameState, seat: str, reply: object) -> Checked:
    if not isinstance(reply, dict) or "vote" not in reply:
        return None, 'The reply needs a "vote" field.'
    reason = reply.get("reason", "")
    if not isinstance(reason, str):
        return None, "reason must be text."
    if len(reason.split()) > MAX_REASON_WORDS:
        return None, f"Give a reason of at most {MAX_REASON_WORDS} words."

    choice = reply["vote"]
    if isinstance(choice, str) and choice.strip().lower() == "skip":
        return {"vote": "skip", "reason": reason}, None
    player = _match(choice, _names(state))
    if player is None:
        return None, f"There is no player called {choice}. Vote for a player or skip."
    if player == seat:
        return None, "You cannot vote for yourself."
    if player in state.out:
        return None, f"{player} is out of the game."
    return {"vote": player, "reason": reason}, None
