"""Saving a game as JSON, so its results can be read again with no API call."""

import json
import subprocess
from importlib.metadata import version
from pathlib import Path

from deadpan.game.state import GameState


def save_transcript(
    state: GameState, folder: Path, players: str, extra: dict | None = None
) -> Path:
    """Write the game to a new file in `folder` and return its path.

    A file that already exists is never overwritten: a game played by LLM agents
    was paid for, and the same seed plays differently each time.
    """
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"seed-{state.seed}-{players}.json"
    copy = 2
    while path.exists():
        path = folder / f"seed-{state.seed}-{players}-{copy}.json"
        copy += 1
    record = {
        "players": players,
        "crewai": version("crewai"),
        "commit": _commit(),
        **(extra or {}),
        "state": state.model_dump(mode="json", exclude={"id"}),
    }
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return path


def _commit() -> str:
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
