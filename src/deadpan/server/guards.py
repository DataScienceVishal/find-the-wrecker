"""Limits on the live server: today's live games and streaming time, and open streams.

The day's counts sit in a small JSON file on the Azure Files share, so a
restart after scaling to zero does not hand them back. Days are UTC days.
"""

import json
import logging
import os
import tempfile
import threading
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

STREAMS_PER_ADDRESS = 3
STREAMS_IN_ALL = 200


def utc_today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def write_json(path: Path, value: dict) -> None:
    """Written beside the file and renamed over it, so a crash cannot leave half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, part = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".part", dir=path.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as sink:
            sink.write(json.dumps(value) + "\n")
        os.replace(part, path)
    finally:
        Path(part).unlink(missing_ok=True)


class DailyBook:
    """Today's live games and seconds of streaming, against the daily limits.

    The file is read once, when the server starts. After that the counts live
    in memory and every change is written through, so a write that fails (the
    share not answering) costs nothing but the next restart's memory of it.
    """

    def __init__(
        self,
        path: Path,
        games_per_day: int,
        streaming_hours: float,
        today: Callable[[], str] = utc_today,
    ):
        self.path = path
        self.games_per_day = games_per_day
        self.streaming_seconds = streaming_hours * 3600
        self.today = today
        # The game thread takes games while the event loop adds streaming time.
        self._lock = threading.Lock()
        # Writes take a lock of their own, so a reader never waits on the share,
        # and writes still land in order, each with the latest counts.
        self._writing = threading.Lock()
        self._day, self._games, self._streamed = self._load()

    def _load(self) -> tuple[str, int, float]:
        if not self.path.is_file():
            return self.today(), 0, 0.0
        try:
            book = json.loads(self.path.read_text(encoding="utf-8"))
            return (
                str(book["day"]),
                int(book["live_games"]),
                float(book["streaming_seconds"]),
            )
        except (OSError, ValueError, KeyError, TypeError) as problem:
            # Read as empty, a damaged book would hand the whole day back.
            log.warning(
                "The daily book at %s is unreadable (%s); today counts as used up.",
                self.path,
                problem,
            )
            return self.today(), self.games_per_day, self.streaming_seconds

    def _roll_over(self) -> None:
        today = self.today()
        if today != self._day:
            self._day, self._games, self._streamed = today, 0, 0.0

    def _save(self) -> None:
        with self._writing:
            with self._lock:
                book = {
                    "day": self._day,
                    "live_games": self._games,
                    "streaming_seconds": self._streamed,
                }
            self._write(book)

    def _write(self, book: dict) -> None:
        try:
            write_json(self.path, book)
        except OSError as problem:
            log.warning(
                "Could not write the daily book at %s (%s); the count stands in memory.",
                self.path,
                problem,
            )

    def games_left(self) -> int:
        with self._lock:
            self._roll_over()
            return max(self.games_per_day - self._games, 0)

    def take_game(self) -> bool:
        with self._lock:
            self._roll_over()
            if self._games >= self.games_per_day:
                return False
            self._games += 1
        self._save()
        return True

    def add_streaming(self, seconds: float) -> None:
        with self._lock:
            self._roll_over()
            self._streamed += seconds
        self._save()

    def streaming_left(self) -> float:
        with self._lock:
            self._roll_over()
            return max(self.streaming_seconds - self._streamed, 0.0)


class StreamLimits:
    """Open streams, counted per address and in all."""

    def __init__(
        self, per_address: int = STREAMS_PER_ADDRESS, in_all: int = STREAMS_IN_ALL
    ):
        self.per_address = per_address
        self.in_all = in_all
        self._open: Counter[str] = Counter()

    def open(self, address: str) -> str | None:
        """None when the stream may open, otherwise the text to send instead."""
        if self._open[address] >= self.per_address:
            return (
                f"This address already has {self.per_address} streams open. "
                "Close one, then press Watch again."
            )
        if sum(self._open.values()) >= self.in_all:
            return "The island is full right now. Try again in a few minutes."
        self._open[address] += 1
        return None

    def close(self, address: str) -> None:
        self._open[address] -= 1
        if self._open[address] <= 0:
            del self._open[address]


def client_address(forwarded: list[str], peer: str | None) -> str:
    """The visitor's address as Azure's ingress reports it.

    `forwarded` is every X-Forwarded-For line in the request, in order. The
    ingress appends the address it saw, so the rightmost entry across all of
    them is the visitor's. Anything to its left came from the client, and
    anyone can write anything there, a whole header line of their own included.
    """
    entries = [
        entry.strip()
        for line in forwarded
        for entry in line.split(",")
        if entry.strip()
    ]
    if entries:
        return entries[-1]
    return peer or "unknown"
