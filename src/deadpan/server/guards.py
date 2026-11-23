"""Limits on the live server: today's live games and streaming time, and open streams.

The day's counts sit in a small JSON file on the Azure Files share, so a
restart after scaling to zero does not hand them back. Days are UTC days.
"""

import ipaddress
import json
import logging
import threading
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from deadpan.llm.jsonfile import write_json

log = logging.getLogger(__name__)

STREAMS_PER_ADDRESS = 3
STREAMS_IN_ALL = 200
# A sixth of the day's 3 hours by default, so that one address reconnecting
# after every cut cannot close live viewing for everyone else.
MINUTES_PER_ADDRESS = 30.0

# RFC 6598's shared address space, used inside carriers' NAT and so never the
# address a visitor reaches Azure from. On the first request after
# scale-to-zero on 2026-11-22, the last X-Forwarded-For entry was
# 100.100.1.42, the activator's own address, after the visitor's.
AZURE_INTERNAL = ipaddress.ip_network("100.64.0.0/10")


def utc_today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


class DailyBook:
    """Today's live games and seconds of streaming, against the daily limits.

    The file is read when the server starts and again inside each save, which
    writes what the file holds plus this replica's counts not yet written. So
    a second replica sharing the book during a rollout loses neither's count,
    and a write that fails (the share not answering) goes in with the next.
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
        self._unsaved_games, self._unsaved_streamed = 0, 0.0

    def _read(self) -> tuple[str, int, float]:
        book = json.loads(self.path.read_text(encoding="utf-8"))
        return (
            str(book["day"]),
            int(book["live_games"]),
            float(book["streaming_seconds"]),
        )

    def _load(self) -> tuple[str, int, float]:
        if not self.path.is_file():
            return self.today(), 0, 0.0
        try:
            return self._read()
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
            self._unsaved_games, self._unsaved_streamed = 0, 0.0

    def _save(self) -> None:
        with self._writing:
            try:
                day, games, streamed = self._read()
            except (OSError, ValueError, KeyError, TypeError):
                # Missing or damaged: what this replica knows is all there is.
                day = None
            with self._lock:
                if day == self._day:
                    # Never lower: a replica that writes its counts whole can
                    # leave the file below what this one has already seen.
                    self._games = max(self._games, games + self._unsaved_games)
                    self._streamed = max(
                        self._streamed, streamed + self._unsaved_streamed
                    )
                written = (self._day, self._unsaved_games, self._unsaved_streamed)
                book = {
                    "day": self._day,
                    "live_games": self._games,
                    "streaming_seconds": self._streamed,
                }
            if self._write(book):
                with self._lock:
                    # A new day since the counts were taken has emptied them.
                    if self._day == written[0]:
                        self._unsaved_games -= written[1]
                        self._unsaved_streamed -= written[2]

    def _write(self, book: dict) -> bool:
        try:
            write_json(self.path, book)
        except OSError as problem:
            log.warning(
                "Could not write the daily book at %s (%s); the count stands in memory.",
                self.path,
                problem,
            )
            return False
        return True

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
            self._unsaved_games += 1
        self._save()
        return True

    def add_streaming(self, seconds: float) -> None:
        with self._lock:
            self._roll_over()
            self._streamed += seconds
            self._unsaved_streamed += seconds
        self._save()

    def streaming_left(self) -> float:
        with self._lock:
            self._roll_over()
            return max(self.streaming_seconds - self._streamed, 0.0)


class CoolDown:
    """When a live game last failed, kept in a file on the share.

    Kept in memory only, it would end whenever a quiet five minutes scaled
    the replica to zero, and each next visit would spend one of the day's
    live games on an endpoint that is still broken. The time is the wall
    clock's, since a monotonic clock starts again with the process.
    """

    def __init__(
        self, path: Path, seconds: float, clock: Callable[[], float] = time.time
    ):
        self.path = path
        self.seconds = seconds
        self.clock = clock
        self._failed_at = self._load()

    def _load(self) -> float | None:
        if not self.path.exists():
            return None
        try:
            return float(json.loads(self.path.read_text(encoding="utf-8"))["failed_at"])
        except (OSError, ValueError, KeyError, TypeError) as problem:
            log.warning(
                "The cool-down at %s is unreadable (%s); it starts again now.",
                self.path,
                problem,
            )
            return self.clock()

    def start(self) -> None:
        self._failed_at = self.clock()
        try:
            write_json(self.path, {"failed_at": self._failed_at})
        except OSError as problem:
            log.warning(
                "Could not save the cool-down at %s (%s); it holds until a restart.",
                self.path,
                problem,
            )

    def active(self) -> bool:
        return (
            self._failed_at is not None
            and self.clock() - self._failed_at < self.seconds
        )


class StreamLimits:
    """Open streams, counted per address and in all, and each address's
    streaming time in the UTC day.

    The time is kept in memory only, so a restart after scaling to zero hands
    it back. It is there for a loop that reconnects all day, which keeps the
    replica awake.
    """

    def __init__(
        self,
        per_address: int = STREAMS_PER_ADDRESS,
        in_all: int = STREAMS_IN_ALL,
        minutes_per_address: float = MINUTES_PER_ADDRESS,
        today: Callable[[], str] = utc_today,
    ):
        self.per_address = per_address
        self.in_all = in_all
        self.minutes_per_address = minutes_per_address
        self.today = today
        self._open: Counter[str] = Counter()
        self._watched: Counter[str] = Counter()
        # An address that was watching a game when it reached a limit, and the
        # id of that game, which a reconnect from it may finish.
        self._may_finish: dict[str, int] = {}
        self._finishing: Counter[str] = Counter()
        self._day = today()
        # Streams open and close on the event loop, and add_watching runs in
        # the worker thread that counts the day's streaming.
        self._lock = threading.Lock()

    def open(self, address: str) -> str | None:
        """None when the stream may open, otherwise the text to send instead."""
        with self._lock:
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
        with self._lock:
            self._open[address] -= 1
            if self._open[address] <= 0:
                del self._open[address]

    def add_watching(self, seconds: float) -> list[str]:
        """Adds `seconds` to each address with a stream open, once however
        many it has open, as the day's pool counts them, and returns those
        that this took past their minutes."""
        limit = self.minutes_per_address * 60
        crossed = []
        with self._lock:
            self._roll_over()
            for address in self._open:
                before = self._watched[address]
                self._watched[address] = before + seconds
                if limit and before < limit <= before + seconds:
                    crossed.append(address)
        return crossed

    def watching(self) -> list[str]:
        """The addresses with a stream open."""
        with self._lock:
            return list(self._open)

    def let_finish(self, addresses: list[str], game: int | None) -> None:
        """Lets each of `addresses`, seen watching `game` as it reached a
        limit, reconnect to finish that game. A record for any other game is
        dropped, since that game has ended."""
        with self._lock:
            self._may_finish = {
                address: kept
                for address, kept in self._may_finish.items()
                if kept == game
            }
            if game is not None:
                self._may_finish.update(dict.fromkeys(addresses, game))

    def start_finishing(self, address: str, game: int | None) -> bool:
        """Whether a stream from `address`, past a limit, may finish `game`:
        only when the address was seen watching it, and one stream at a time.
        A True must be followed by stop_finishing."""
        with self._lock:
            if game is None or self._may_finish.get(address) != game:
                return False
            if self._finishing[address]:
                return False
            self._finishing[address] += 1
            return True

    def stop_finishing(self, address: str) -> None:
        with self._lock:
            self._finishing[address] -= 1
            if self._finishing[address] <= 0:
                del self._finishing[address]

    def used_up(self, address: str) -> str | None:
        """The text to send an address that has streamed its minutes today,
        or None while it may stream. A limit of 0 is no limit."""
        with self._lock:
            self._roll_over()
            watched = self._watched[address]
        if not self.minutes_per_address or watched < self.minutes_per_address * 60:
            return None
        return (
            f"This address has watched for {self.minutes_per_address:g} minutes "
            "today, the most one address may. It can watch again from midnight UTC."
        )

    def _roll_over(self) -> None:
        today = self.today()
        if today != self._day:
            self._day, self._watched, self._may_finish = today, Counter(), {}


def _inside_azure(entry: str) -> bool:
    try:
        return ipaddress.ip_address(entry) in AZURE_INTERNAL
    except ValueError:
        return False


def client_address(forwarded: list[str], peer: str | None) -> str:
    """The visitor's address as Azure's ingress reports it.

    `forwarded` is every X-Forwarded-For line in the request, in order. The
    ingress appends the address it saw, so the rightmost entry across all of
    them is the visitor's, except on a cold start, when the activator appends
    its own after it. So one trailing entry inside AZURE_INTERNAL is passed
    over, and never more than one: anything further left came from the
    client, and anyone can write anything there, a whole header line of their
    own included.
    """
    entries = [
        entry.strip()
        for line in forwarded
        for entry in line.split(",")
        if entry.strip()
    ]
    if len(entries) >= 2 and _inside_azure(entries[-1]):
        return entries[-2]
    if entries:
        return entries[-1]
    return peer or "unknown"
