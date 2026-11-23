from pathlib import Path

from deadpan.game.board import load_board, parse_board
from deadpan.game.state import GameState, JobProgress, Seat

SMALL_MAP = {
    "name": "test-line",
    "start": "Hall",
    "rooms": {
        "Tower": ["Store"],
        "Store": ["Tower", "Hall"],
        "Hall": ["Store", "Dock"],
        "Dock": ["Hall"],
    },
    "jobs": [
        {"id": "sweep", "label": "sweep the floor", "room": "Hall", "ticks": 1},
        {"id": "count", "label": "count the stores", "room": "Store", "ticks": 1},
        {"id": "lamp", "label": "light the lamp", "room": "Tower", "ticks": 2},
        {"id": "rope", "label": "coil the rope", "room": "Dock", "ticks": 1},
    ],
}

SQUARE_MAP = {
    "name": "test-square",
    "start": "A",
    "rooms": {"A": ["B", "C"], "B": ["A", "D"], "C": ["A", "D"], "D": ["B", "C"]},
    "jobs": [{"id": "a1", "label": "a job", "room": "A", "ticks": 1}],
}

SMALL_BOARD = parse_board(SMALL_MAP)

NAMES = ["Ada", "Bram", "Cleo", "Dev", "Esme", "Finn"]

KEEPER_JOBS = {
    "Ada": ["sweep", "count", "lamp"],
    "Cleo": ["count", "lamp", "rope"],
    "Dev": ["sweep", "rope", "lamp"],
    "Esme": ["rope", "sweep", "count"],
    "Finn": ["lamp", "count", "sweep"],
}


def at(**rooms: str) -> dict[str, str]:
    """Everyone in Hall, except the players named here."""
    return {name: rooms.get(name, "Hall") for name in NAMES}


def make_state(**changes) -> GameState:
    """A game on the small map with Bram as the wrecker and everyone in Hall.

    Keyword arguments replace whole fields, so each test spells out only
    what it is about.
    """
    jobs = {job["id"]: job for job in SMALL_MAP["jobs"]}
    fields = {
        "seed": 1,
        "seats": [
            Seat(name=name, role="wrecker" if name == "Bram" else "keeper")
            for name in NAMES
        ],
        "wrecker": "Bram",
        "jobs": {
            name: [
                JobProgress(job=j, room=jobs[j]["room"], needed=jobs[j]["ticks"])
                for j in ids
            ]
            for name, ids in KEEPER_JOBS.items()
        },
        "cover": ["count", "rope", "sweep"],
        "positions": at(),
        "ready_at": 3,
    }
    fields.update(changes)
    return GameState(**fields)


ISLAND = load_board(Path(__file__).parent.parent / "data" / "maps" / "island.json")


class Calendar:
    """Today's UTC date, as a test sets it."""

    def __init__(self, day="2026-11-22"):
        self.day = day

    def __call__(self):
        return self.day


class RecordingPlayer:
    """Wraps another player and keeps every view it is shown."""

    def __init__(self, inner):
        self.inner = inner
        self.views = []

    def take_turn(self, view):
        self.views.append(view)
        return self.inner.take_turn(view)


class NetworkCallInTest(BaseException):
    """Raised by conftest.py in place of any request through httpx's real
    transport. A BaseException, because the OpenAI SDK catches Exception,
    pytest-socket's error included, and retries it into an APIConnectionError."""
