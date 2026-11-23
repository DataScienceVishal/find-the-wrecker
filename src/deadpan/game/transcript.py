"""Saving a game as JSON, so its results can be read again with no API call.

A transcript holds the final state, which already has every tick's trail and
sightings and every meeting, plus every meeting turn: the view a seat was
shown, the prompt that view rendered to, and the reply as it came back. The
evaluation re-votes offline on those views, so they must be exactly what the
players saw.
"""

import json
import os
import subprocess
from importlib.metadata import version
from pathlib import Path

from deadpan.game.state import GameState
from deadpan.game.views import View, render
from deadpan.players.base import Player

# A transcript with no format field is pilot seed 7, the first game gpt-5-mini
# played, saved before turns were recorded. 2 adds the turns.
FORMAT = 2


class TurnRecorder:
    """Wraps each seat's player and keeps every meeting turn it plays.

    Moves are not kept, because the trail already records every one.
    """

    def __init__(self) -> None:
        self.turns: list[dict] = []

    def wrap(self, players: dict[str, Player]) -> dict[str, Player]:
        return {name: _Recorded(player, self.turns) for name, player in players.items()}


class _Recorded:
    def __init__(self, inner: Player, turns: list[dict]):
        self.inner = inner
        self.turns = turns

    def take_turn(self, view: View) -> dict | str:
        reply = self.inner.take_turn(view)
        if view.phase != "act":
            self.turns.append(
                {
                    "meeting": view.meeting_now.number,
                    "seat": view.seat,
                    "phase": view.phase,
                    "retry_reason": view.retry_reason,
                    "prompt": render(view),
                    "reply": reply,
                    "view": view.model_dump(mode="json"),
                }
            )
        return reply


def save_transcript(
    state: GameState,
    folder: Path,
    players: str,
    extra: dict | None = None,
    turns: list[dict] | None = None,
) -> Path:
    """Write the game to a new file in `folder` and return its path.

    A file that already exists is never overwritten: a game played by LLM agents
    was paid for, and the same seed plays differently each time.
    """
    folder.mkdir(parents=True, exist_ok=True)
    record = {
        "format": FORMAT,
        "players": players,
        "crewai": version("crewai"),
        "commit": _commit(),
        **(extra or {}),
        "state": state.model_dump(mode="json", exclude={"id"}),
        "turns": turns or [],
    }
    text = json.dumps(record, indent=2, default=str) + "\n"
    stem = f"seed-{state.seed}-{players}"
    path = folder / f"{stem}.json"
    copy = 2
    while True:
        # Mode "x" refuses a file that exists, at the moment of opening it, so
        # a save that lands between looking and writing cannot replace a game.
        try:
            with path.open("x", encoding="utf-8") as sink:
                sink.write(text)
            return path
        except FileExistsError:
            path = folder / f"{stem}-{copy}.json"
            copy += 1


def _commit() -> str:
    # The server's image has no git, so its build passes the commit in.
    built = os.getenv("DEADPAN_COMMIT")
    if built:
        return built
    try:
        done = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return done.stdout.strip()
