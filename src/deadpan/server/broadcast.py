"""The game thread and the viewers' queues, and the handover between them.

Games run in a worker thread, because the Flow's kickoff blocks. Each event is
handed to the asyncio loop that serves the streams, one queue per viewer. The
current game's events are kept, so a viewer who arrives late catches up first,
and so does one who reconnects after the ingress cuts a stream (240 seconds is
the request timeout in Microsoft's Container Apps ingress documentation).
"""

import asyncio
import contextlib
import itertools
import logging
import math
import threading
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Literal

from deadpan.llm.adapter import CALLS_STOPPED, CallsStopped
from deadpan.server.events import EventObserver, end_event, intermission_event
from deadpan.server.games import GameStopped, NextGame, Programme

log = logging.getLogger(__name__)

SERVER_ERROR = "The game stopped because of a problem on the server."
CHOICE_FAILED = "The server could not choose the next game; it will try again shortly."
NOBODY_WATCHING = "The live game stopped early: nobody was watching."

Showing = Literal["idle", "live", "replay", "intermission", "closed"]

# Put in a viewer's queue to end that stream.
_END = object()

# How long stop() waits beyond the LLM timeout, for the reply in flight to be
# booked in the spend ledger and the game's transcript saved, both on the share.
# Nothing has timed a write to the share, so this is a judgement.
WIND_DOWN_SECONDS = 5.0

# A live game is taken from the day's book only once someone has been watching,
# without a break, for this long, so a visit of a moment, or a script poking
# /live, uses none of the day's live games.
WATCH_BEFORE_LIVE_SECONDS = 10

# A live game nobody has watched for this long ends at its next hook. The page
# closes its stream while its tab is hidden, so this is how long a viewer can
# look at another tab and still come back to the same game.
UNWATCHED_LIVE_SECONDS = 60


STOPPING = "the server is stopping, so the game ends here"


class _Stopping(GameStopped):
    """Ends a game at its next observer hook once stop() has been called.

    A GameStopped, so that games.py, which cannot import this module, takes
    it for a planned end and starts no cool-down.
    """


class _PlannedStops(logging.Filter):
    """Drops the ERROR CrewAI logs for any exception that ends a listener,
    where the exception is one of the server's own planned stops. CrewAI
    attaches no exception to the record, so its text is all there is to go on.
    """

    PLANNED = (f": {STOPPING}", f": {NOBODY_WATCHING}", f": {CALLS_STOPPED}")

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.getMessage().endswith(self.PLANNED)


logging.getLogger("crewai.flow.runtime").addFilter(_PlannedStops())


@dataclass(frozen=True)
class Pacing:
    """Seconds of waiting, so a viewer can follow what the engine does at once."""

    tick: float = 1.2
    reveal: float = 2.5
    think: float = 3.0
    intermission: float = 20.0


NO_WAIT = Pacing(0, 0, 0, 0)


@dataclass(frozen=True)
class Event:
    id: int
    type: str
    data: dict


class Broadcast:
    """Plays the programme's games one after another while anyone is watching.

    `stop_after` ends every stream after that many games, which is how the tests
    get a stream that finishes.
    """

    def __init__(
        self,
        programme: Programme,
        pacing: Pacing = Pacing(),
        *,
        stop_after: int | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.programme = programme
        self.pacing = pacing
        self.stop_after = stop_after
        self.clock = clock
        # Counting from the start time in milliseconds, so a later server
        # process never hands out an id an earlier one used.
        self._ids = itertools.count(int(time.time() * 1000))
        self._changed = threading.Condition()
        self._history: list[Event] = []
        # The game that finished last, its `end` included, kept until the next
        # `game` begins, for a reconnect whose cut came before it saw `end`.
        self._last_game: list[Event] = []
        self._queues: set[asyncio.Queue] = set()
        self._game_id: int | None = None
        self._intermission_ends: float | None = None
        self._showing: Showing = "idle"
        self._closed_text: str | None = None
        self._finished = False
        self._stopped = False
        self._think = 0.0
        self._calls_llm = False
        # Readings of self.clock(): since when someone has watched, and since
        # when nobody has. One of the two is always None. A live game waits on
        # the first before it starts, and is ended by the second.
        self._watched_since: float | None = None
        self._empty_since: float | None = clock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None

    @property
    def viewers(self) -> int:
        with self._changed:
            return len(self._queues)

    @property
    def showing(self) -> Showing:
        return self._showing

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def closed(self) -> bool:
        return self._closed_text is not None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._thread = threading.Thread(target=self._run, name="broadcast", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        # First, so that the referee's re-ask after a rejected reply, which
        # comes with no observer hook before it, cannot send a call inside
        # the wait below that would then go unbooked.
        self.programme.stop_calls()
        with self._changed:
            self._stopped = True
            queues = list(self._queues)
            self._changed.notify_all()
        self._deliver(_END, queues)
        if self._thread is None:
            return
        # A call already sent to Azure cannot be cancelled, and the process
        # ends soon after this returns. Killed mid-call, the game thread would
        # never book what Azure bills for that call, so it is waited for.
        waited = self.programme.call_timeout + WIND_DOWN_SECONDS
        self._thread.join(timeout=waited)
        if self._thread.is_alive():
            log.warning(
                "The game thread is still running %g s after stop(). If it has a "
                "call to Azure in flight and the process ends now, that call is "
                "never written to the spend ledger, which then counts less than "
                "Azure bills.",
                waited,
            )

    def close_for_today(self, text: str) -> None:
        """After the game being played, every stream gets `closed` and ends."""
        with self._changed:
            self._closed_text = text
            self._changed.notify_all()

    def reopen(self) -> None:
        with self._changed:
            self._closed_text = None
            if self._showing == "closed":
                self._showing = "idle"
            self._changed.notify_all()

    async def subscribe(self, last_id: int | None = None) -> AsyncIterator[Event]:
        queue: asyncio.Queue = asyncio.Queue()
        with self._changed:
            missed_end = self._missed_end(last_id)
            closed = self._closed_text is not None and not self._in_play(last_id)
            backlog = self._catch_up(last_id)
            # Sent the end it missed, a viewer has its game, and the page
            # stops there, so it does not stay to start another.
            ended = missed_end or self._finished or closed
            if not ended:
                if not self._queues:
                    self._watched_since, self._empty_since = self.clock(), None
                self._queues.add(queue)
                self._changed.notify_all()
        try:
            for event in backlog:
                yield event
            if ended:
                return
            while (item := await queue.get()) is not _END:
                yield item
        finally:
            with self._changed:
                if queue in self._queues:
                    self._queues.remove(queue)
                    if not self._queues:
                        self._watched_since, self._empty_since = None, self.clock()
                self._changed.notify_all()

    @property
    def game_in_play(self) -> int | None:
        """The game being played, by its `game` event's id, or None between
        games."""
        with self._changed:
            history = self._history
            return history[0].id if history and history[0].type == "game" else None

    def in_play(self, last_id: int | None) -> bool:
        """Whether `last_id` falls inside the game being played."""
        with self._changed:
            return self._in_play(last_id)

    def _in_play(self, last_id: int | None) -> bool:
        history = self._history
        return (
            last_id is not None
            and bool(history)
            and history[0].type == "game"
            and history[0].id <= last_id <= history[-1].id
        )

    def _missed_end(self, last_id: int | None) -> bool:
        """Whether `last_id` is inside the game that finished last, before its
        `end`. Called with the lock held."""
        game = self._last_game
        return (
            last_id is not None and bool(game) and game[0].id <= last_id < game[-1].id
        )

    def _catch_up(self, last_id: int | None) -> list[Event]:
        """What a viewer is sent first. Called with the lock held."""
        history = self._history
        if (
            last_id is not None
            and history
            and history[0].id <= last_id <= history[-1].id
        ):
            events = [event for event in history if event.id > last_id]
        elif self._missed_end(last_id):
            events = [event for event in self._last_game if event.id > last_id]
        else:
            events = list(history)
        if events and events[-1].type == "intermission" and self._intermission_ends:
            left = max(0, math.ceil(self._intermission_ends - self.clock()))
            last = events[-1]
            events[-1] = Event(last.id, last.type, {**last.data, "seconds": left})
        return events

    def _deliver(self, item: object, queues: list[asyncio.Queue]) -> None:
        if self._loop is None:
            return
        # The loop may already be closed while the server shuts down.
        with contextlib.suppress(RuntimeError):
            for queue in queues:
                self._loop.call_soon_threadsafe(queue.put_nowait, item)

    def _wait(self, until: Callable[[], bool], seconds: float | None = None) -> None:
        with self._changed:
            self._changed.wait_for(lambda: self._stopped or until(), timeout=seconds)

    def _pause(self, seconds: float) -> None:
        """A wait inside a game, which only stop() cuts short."""
        if seconds > 0:
            self._wait(lambda: False, seconds)

    def _emit(self, kind: str, payload: dict) -> None:
        if kind == "result":
            self._pause(self.pacing.reveal)
        with self._changed:
            event_id = next(self._ids)
            if kind == "game":
                self._game_id = event_id
                self._last_game = []
            if kind in ("game", "intermission"):
                self._history = []
            event = Event(event_id, kind, {"game_id": self._game_id, **payload})
            self._history.append(event)
            if kind == "end":
                # A viewer who arrives between games is sent only the countdown:
                # the finished game's `end` would tell the page to stop watching.
                self._last_game, self._history = self._history, []
            # Only the viewers already here: one who arrives later gets this
            # event from the history, never twice.
            queues = list(self._queues)
        self._deliver(event, queues)
        if kind == "tick":
            self._pause(self.pacing.tick)
        elif kind == "thinking":
            self._pause(self._think)

    def _emit_from_game(self, kind: str, payload: dict) -> None:
        self._emit(kind, payload)
        # An LLM player is asked for each turn right after a hook, so a game
        # ended here makes no further call to Azure. The re-ask after a
        # rejected reply has no hook before it, and stop() reaches that call
        # through the provider instead. Checked after the event's pause,
        # which stop() cuts short.
        if self._stopped:
            raise _Stopping(STOPPING)
        # Read once: a viewer arriving sets it back to None from the event loop.
        empty_since = self._empty_since
        if (
            self._calls_llm
            and empty_since is not None
            and self.clock() - empty_since >= UNWATCHED_LIVE_SECONDS
        ):
            log.info(
                "Stopping a live game: nobody has watched it for %d s.",
                UNWATCHED_LIVE_SECONDS,
            )
            raise GameStopped(NOBODY_WATCHING)

    def _choose(self) -> NextGame | None:
        """The next game, or None if every viewer left while a live one waited."""
        if self.programme.next_calls_llm() and not self._viewers_stay():
            return None
        return self.programme.next_game()

    def _viewers_stay(self) -> bool:
        """Waits until the room has been watched for WATCH_BEFORE_LIVE_SECONDS,
        counting from its first viewer. False if everyone leaves first, or the
        broadcast stops or closes for the day."""
        with self._changed:
            while self._queues and not self._stopped and self._closed_text is None:
                left = self._watched_since + WATCH_BEFORE_LIVE_SECONDS - self.clock()
                if left <= 0:
                    return True
                self._changed.wait(left)
        return False

    def _run(self) -> None:
        played = 0
        while not self._stopped:
            if self._closed_text is not None:
                self._end_streams(self._closed_text)
                self._wait(lambda: self._closed_text is None)
                continue
            self._wait(lambda: bool(self._queues) or self._closed_text is not None)
            if self._stopped or self._closed_text is not None:
                continue
            try:
                game = self._choose()
            except Exception:
                log.exception("Choosing the next game failed; trying again shortly.")
                self._emit("notice", {"text": CHOICE_FAILED})
                self._wait(
                    lambda: self._closed_text is not None, self.pacing.intermission
                )
                continue
            if game is None:
                continue
            self._play(game)
            played += 1
            if self.stop_after is not None and played >= self.stop_after:
                self._end_streams(None)
                return
            if self._closed_text is not None:
                continue
            if not self.viewers:
                with self._changed:
                    self._history = []
                    self._showing = "idle"
                continue
            self._intermission()

    def _play(self, game: NextGame) -> None:
        with self._changed:
            self._showing = game.mode
            self._intermission_ends = None
        self._calls_llm = game.calls_llm
        self._think = 0.0 if game.calls_llm else self.pacing.think
        self._emit("game", game.opening)
        if game.notice:
            self._emit("notice", {"text": game.notice})
        try:
            state = game.play(EventObserver(self._emit_from_game))
        except (_Stopping, CallsStopped):
            # stop() has already ended every stream, so nobody is left to tell.
            return
        except GameStopped as stopped:
            self._emit("notice", {"text": str(stopped)})
            self._emit("end", end_event(None))
        except Exception:
            log.exception("A game failed part way.")
            self._emit("notice", {"text": SERVER_ERROR})
            self._emit("end", end_event(None))
        else:
            self._emit("end", end_event(state))

    def _intermission(self) -> None:
        try:
            mode, left = self.programme.outlook()
        except Exception:
            log.exception("Could not tell what the next game will be.")
            mode, left = "replay", 0
        seconds = self.pacing.intermission
        with self._changed:
            self._intermission_ends = self.clock() + seconds
            self._showing = "intermission"
        self._emit("intermission", intermission_event(math.ceil(seconds), mode, left))
        self._wait(lambda: self._closed_text is not None, seconds)
        if not self.viewers:
            with self._changed:
                self._history = []
                self._showing = "idle"

    def _end_streams(self, closed_text: str | None) -> None:
        """Ends every stream: with `closed` for the day, or quietly when finished."""
        if closed_text is not None:
            self._emit("closed", {"text": closed_text})
        with self._changed:
            queues = list(self._queues)
            if closed_text is None:
                self._finished = True
            else:
                self._history = []
                self._showing = "closed"
        self._deliver(_END, queues)
