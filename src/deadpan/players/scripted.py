"""Players without an LLM: a simple honest policy, a random one, and a canned one.

The scripted and random players each keep their own random generator, seeded
from the game seed and their name, so changing one player never shifts the
deal's draws or another player's.
"""

import copy
import random

from deadpan.game.board import Board, path
from deadpan.game.turns import FALLBACKS
from deadpan.game.views import View


class ScriptedPlayer:
    """Keepers do their jobs and tell the truth; the wrecker strikes when alone.

    AgentPlayer hands every act turn to one of these, so these are also the
    movement rules of every LLM game.
    """

    def __init__(self, name: str, seed: int, board: Board):
        self.name = name
        self.board = board
        self.rng = random.Random(f"{seed}-{name}")

    def take_turn(self, view: View) -> dict:
        if view.phase == "act":
            return self._act(view)
        if view.phase == "speak":
            return {
                "claims": self._claims(view),
                "suspect": self._suspect(view),
                "speech": "",
            }
        return {"vote": self._vote(view), "reason": ""}

    def _act(self, view: View) -> dict:
        if view.role == "wrecker":
            if view.tick + 1 >= view.ready_at and len(view.here) == 1:
                return {"do": "eliminate", "target": view.here[0]}
            return {"do": "move", "to": self.rng.choice(view.exits)}

        unfinished = [job for job in view.jobs if job.done < job.needed]
        if any(job.room == view.room for job in unfinished):
            return {"do": "work"}
        if not unfinished:
            return {"do": "move", "to": self.rng.choice(view.exits)}
        # min keeps the first of equally short routes, so ties go to job order.
        route = min(
            (path(self.board, view.room, job.room) for job in unfinished), key=len
        )
        return {"do": "move", "to": route[1]}

    def _claims(self, view: View) -> list[dict]:
        first, last = view.claim_ticks()
        if view.role == "wrecker":
            room = view.cover[0].room
            ticks = [t for t in (last - 1, last) if t >= first]
            return [{"tick": t, "room": room, "saw": []} for t in ticks]
        recent = [s for s in view.seen if s.tick >= first][-3:]
        return [{"tick": s.tick, "room": s.room, "saw": list(s.others)} for s in recent]

    def _suspect(self, view: View) -> str | None:
        meeting = view.meeting_now
        if view.role == "wrecker":
            return meeting.called_by if meeting.called_by != view.seat else None

        first, _ = view.claim_ticks()
        for strike in reversed(view.witnessed):
            if strike.tick >= first and strike.by not in view.known_out:
                return strike.by
        if meeting.body_room is None:
            return None
        for sighting in reversed(view.seen):
            if sighting.tick < meeting.tick - 2:
                break
            if sighting.room == meeting.body_room:
                for other in sighting.others:
                    if other not in view.known_out:
                        return other
        return None

    def own_vote(self, view: View) -> str:
        """The vote with no help from the meeting's caller: a suspect this
        player found from its own sightings, or a skip."""
        return self._suspect(view) or "skip"

    def _vote(self, view: View) -> str:
        suspect = self._suspect(view)
        if suspect is None and view.role == "keeper":
            # A keeper with no suspect of its own backs the caller's. Over seeds
            # 1 to 1,200, played with and without this block on 2026-11-22, it is
            # the difference between someone going ashore in 754 of 1,259
            # meetings and in 132 of 1,555.
            meeting = view.meeting_now
            callers = [s for s in meeting.statements if s.seat == meeting.called_by]
            if callers and callers[0].suspect not in (None, view.seat):
                suspect = callers[0].suspect
        return suspect or "skip"


class RandomPlayer:
    """The chance baseline: a uniform pick among the legal moves and votes,
    skip included. Its statements make no claims and name a random suspect.
    """

    def __init__(self, name: str, seed: int):
        self.name = name
        self.rng = random.Random(f"{seed}-{name}")

    def take_turn(self, view: View) -> dict:
        if view.phase == "act":
            return self.rng.choice(legal_actions(view))
        others = [p for p in view.players if p != view.seat and p not in view.known_out]
        if view.phase == "speak":
            return {
                "claims": [],
                "suspect": self.rng.choice([*others, None]),
                "speech": "",
            }
        return {"vote": self.rng.choice([*others, "skip"]), "reason": ""}


def legal_actions(view: View) -> list[dict]:
    options = [{"do": "move", "to": room} for room in view.exits]
    options.append({"do": "wait"})
    if any(j.room == view.room and j.done < j.needed for j in view.jobs):
        options.append({"do": "work"})
    if view.room == view.bell_room and view.bell_left:
        options.append({"do": "ring"})
    if view.role == "wrecker" and view.tick + 1 >= view.ready_at:
        options.extend({"do": "eliminate", "target": name} for name in view.here)
    return options


class CannedPlayer:
    """Hands back a fixed list of replies, then the fallback for the phase."""

    def __init__(self, replies: list):
        self.replies = list(replies)

    def take_turn(self, view: View) -> dict:
        if self.replies:
            return self.replies.pop(0)
        return copy.deepcopy(FALLBACKS[view.phase])
