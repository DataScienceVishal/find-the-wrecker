"""The guards on live games, and the pool of recorded games shown instead.

The guards are checked in the order blocked() lists them, which is the order
the README gives, and the first that refuses gives the reason. `/status` shows
that reason in full; viewers get a shorter notice.
"""

import logging
import random
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from deadpan.game.board import Board
from deadpan.game.rules import deal
from deadpan.game.state import GameConfig, GameState
from deadpan.game.turns import Observer
from deadpan.llm.adapter import AzureProvider, CallsStopped, LedgerUnwritable
from deadpan.llm.budget import BudgetExceeded, SpendLedger
from deadpan.main import DeadpanFlow, explain_failure, flow_inputs, play_agent_game
from deadpan.players.recorded import play_again, replays_exactly
from deadpan.players.scripted import ScriptedPlayer
from deadpan.review import load_transcript
from deadpan.server.events import game_event
from deadpan.server.guards import CoolDown, DailyBook

log = logging.getLogger(__name__)

SWITCHED_OFF = "LIVE_GAMES_ENABLED is false"
USED_UP = "today's live games are used up"
NO_AZURE = "the Azure settings are missing"
NO_PRICES = (
    "LLM_PRICE_INPUT_PER_M and LLM_PRICE_OUTPUT_PER_M are not both set, "
    "so the ceiling cannot be enforced"
)
NO_SHARE = "the spend ledger is not on persistent storage"
SPENT = "the spend ceiling is reached"
NO_LEDGER = "the spend ledger cannot be read"
NO_LEDGER_FILE = (
    "there is no spend ledger on the share. On a new share, run "
    "`serve --create-ledger` once to write an empty one. On a share that has "
    "booked calls, restore the file instead, perhaps from a .part file beside "
    "it, or the lifetime ceiling would count from zero"
)
UNWRITABLE = (
    "the spend ledger could not book a call, so live games stay off until the "
    "server restarts"
)

# A game stopped by a failed call has still taken one of the day's live games,
# so with no wait a broken endpoint would use the whole day up in minutes.
COOL_DOWN_SECONDS = 15 * 60
COOLING_DOWN = f"a live game failed less than {COOL_DOWN_SECONDS // 60} minutes ago"

USED_UP_NOTICE = "Today's live games are used up; this is a recorded game."
SPENT_NOTICE = "Live games have used their budget; this is a recorded game."
COOLING_DOWN_NOTICE = (
    f"Live games pause for {COOL_DOWN_SECONDS // 60} minutes after one fails; "
    "this is a recorded game."
)
PAUSED_NOTICE = "Live games are paused; this is a recorded game."
NO_RECORDINGS_NOTICE = (
    "No recorded games are available; this game is played by scripted players."
)
NOTICES = {
    USED_UP: USED_UP_NOTICE,
    SPENT: SPENT_NOTICE,
    COOLING_DOWN: COOLING_DOWN_NOTICE,
}

AZURE_FAILED = "The live game stopped early: a call to Azure failed."
BUDGET_SPENT = "The live game stopped: live games have used their budget."
LEDGER_FAILED = "The live game stopped: the spend ledger could not be written."


class GameStopped(Exception):
    """A live game ended early. The message is what viewers are told."""


@dataclass
class NextGame:
    mode: Literal["live", "replay"]
    played_by: str
    opening: dict
    play: Callable[[Observer], GameState]
    calls_llm: bool
    notice: str | None = None


@dataclass(frozen=True)
class Recording:
    path: Path
    played_by: str


class ReplayPool:
    """Finished games played by LLM players that replay to the same end,
    rejected replies aside, shown when no live game may run.

    It keeps paths, not games: each game is read back from disk when it is
    picked, so memory does not grow with every live game saved to the share.
    A game is only ever shown once it has been played again here, whether
    that happened as the pool was made or later, in add_later's thread.
    """

    def __init__(self, folders: list[Path], board: Board, rng: random.Random):
        self.board = board
        self.rng = rng
        self.recordings: list[Recording] = []
        self._last: Path | None = None
        # The game thread picks and adds while add_later's thread adds.
        self._lock = threading.Lock()
        for folder in folders:
            for path in _saved_games(folder):
                self.add(path)

    def add_later(self, folder: Path) -> threading.Thread:
        """Checks the games in `folder` in a thread of its own, adding each
        one that replays as soon as it is checked, and returns the thread.

        For the share, where every live game is saved: each check reads a
        whole transcript and plays it again, and the start would otherwise
        wait for all of them before the port opened.
        """

        def check_all() -> None:
            for path in _saved_games(folder):
                self.add(path)

        checker = threading.Thread(target=check_all, name="replay-check", daemon=True)
        checker.start()
        return checker

    def add(self, path: Path) -> bool:
        with self._lock:
            if any(recording.path == path for recording in self.recordings):
                return False
        # Nothing odd on the share, such as a file cut short by a replica killed
        # mid-save, may stop the server starting.
        try:
            record, state = load_transcript(path)
        except Exception:
            log.exception("Not replaying %s: it cannot be read.", path)
            return False
        # Recorded games are there to show again games an LLM played, and a
        # scripted game saved under transcripts/, as `kickoff --save` saves
        # one, would otherwise be shown as one of them.
        if record.get("players") == "scripted":
            log.info("Not replaying %s: it was played by scripted players.", path)
            return False
        try:
            replays = replays_exactly(state, self.board)
        except Exception:
            log.exception("Not replaying %s: playing it again failed.", path)
            return False
        if not replays:
            log.info("Not replaying %s: unfinished, or it no longer replays.", path)
            return False
        played_by = record.get("model") or record.get("players") or "unknown"
        with self._lock:
            # A live game's own add and add_later's thread can both reach it.
            if any(recording.path == path for recording in self.recordings):
                return False
            self.recordings.append(Recording(path, played_by))
        return True

    def pick(self) -> tuple[Recording, GameState]:
        """A recording other than the last one shown, when there are two or
        more, with its game read back. One that can no longer be read is
        dropped, and another is tried."""
        while True:
            with self._lock:
                if not self.recordings:
                    raise LookupError("No recorded game can be read any more.")
                fresh = [r for r in self.recordings if r.path != self._last]
                chosen = self.rng.choice(fresh or self.recordings)
            try:
                _, state = load_transcript(chosen.path)
            except Exception:
                log.exception("Dropping %s from the replays.", chosen.path)
                with self._lock:
                    self.recordings.remove(chosen)
                continue
            self._last = chosen.path
            return chosen, state

    def __len__(self) -> int:
        with self._lock:
            return len(self.recordings)


def _saved_games(folder: Path) -> list[Path]:
    return sorted(folder.rglob("*.json")) if folder.is_dir() else []


class Programme:
    """Takes a live game from the daily book as it starts, so one that fails
    part way still counts against the day, and falls back to scripted players
    when no recording has loaded.

    Live games go through DeadpanFlow, which deals with the default GameConfig,
    so there is no other config to pass in.
    """

    def __init__(
        self,
        *,
        players: Literal["agents", "scripted"],
        live_enabled: bool,
        board: Board,
        book: DailyBook,
        pool: ReplayPool,
        provider: AzureProvider | None,
        ledger: SpendLedger,
        persistent: bool,
        transcripts: Path,
        rng: random.Random,
        cool_down: CoolDown,
    ):
        self.players = players
        self.live_enabled = live_enabled
        self.board = board
        self.book = book
        self.pool = pool
        self.provider = provider
        self.ledger = ledger
        self.persistent = persistent
        self.transcripts = transcripts
        self.rng = rng
        self.cool_down = cool_down
        self._ledger_failed = False
        self._ledger_problem: str | None = None

    def blocked(self) -> str | None:
        """Why a live game may not start now, or None when one may."""
        if not self.live_enabled:
            return SWITCHED_OFF
        if self.players == "scripted":
            return None
        if self.provider is None:
            return NO_AZURE
        if not self.ledger.priced:
            return NO_PRICES
        if not self.persistent:
            return NO_SHARE
        if self.book.games_left() == 0:
            return USED_UP
        # The adapter refuses every call once the ledger has failed to book one,
        # and a ledger that reads fine passes check() below, so without this a
        # live game would start and stop at its first ask, each one using up
        # one of the day's games.
        if self._ledger_failed:
            return UNWRITABLE
        try:
            self.ledger.check()
        except BudgetExceeded:
            self._note_ledger(None)
            return SPENT
        except FileNotFoundError:
            # Not logged here, where every /status would log it: the server
            # says so once as it starts, and /status names the fix.
            return NO_LEDGER_FILE
        except (OSError, ValueError) as problem:
            # A damaged ledger, or a share that stopped answering: no live game
            # without a ledger that can be trusted, but recorded games go on.
            self._note_ledger(str(problem))
            return NO_LEDGER
        self._note_ledger(None)
        # Checked last, so that when the day is used up or the budget spent,
        # /status names that rather than a wait that will be over in minutes.
        if self.cool_down.active():
            return COOLING_DOWN
        return None

    def _note_ledger(self, problem: str | None) -> None:
        """Logs the ledger's problem as it begins and ends, and not each time
        blocked() runs into it: every /status runs blocked(), and a flood of
        them would each write a line to the server's log, which is billed by
        the GB and capped."""
        if problem == self._ledger_problem:
            return
        if problem is None:
            log.info("The spend ledger can be read again.")
        else:
            log.warning("The spend ledger cannot be read: %s", problem)
        self._ledger_problem = problem

    def next_game(self) -> NextGame:
        reason = self.blocked()
        if reason is None and self.players == "scripted":
            return self._scripted()
        if reason is None and self.book.take_game():
            return self._live()
        if not len(self.pool):
            return self._scripted(NO_RECORDINGS_NOTICE)
        recording, state = self.pool.pick()
        return self._replay(recording, state, NOTICES.get(reason, PAUSED_NOTICE))

    def outlook(self) -> tuple[str, int]:
        """What the next game will be, and the live games left today."""
        mode = "live" if self.blocked() is None else "replay"
        return mode, self.book.games_left()

    def next_calls_llm(self) -> bool:
        """Whether next_game() would now start a game with the LLM players.

        outlook() cannot tell: it calls a game by scripted players live too.
        """
        return self.players == "agents" and self.blocked() is None

    def stop_calls(self) -> None:
        """Sends nothing more to Azure, for a server that is stopping."""
        if self.provider is not None:
            self.provider.stop_calls()

    @property
    def call_timeout(self) -> float:
        """Seconds the Azure client waits on each attempt at a call."""
        if self.provider is None:
            return 0.0
        return self.provider.settings.timeout_seconds

    def _walkers(self, seed: int) -> dict[str, ScriptedPlayer]:
        names = GameConfig().names
        return {name: ScriptedPlayer(name, seed, self.board) for name in names}

    def _opening(self, mode: str, played_by: str, seed: int) -> dict:
        return game_event(
            mode, played_by, deal(seed, GameConfig(), self.board), self.board
        )

    def _scripted(self, notice: str | None = None) -> NextGame:
        seed = self.rng.randrange(1_000_000)

        def play(observer: Observer) -> GameState:
            flow = DeadpanFlow(
                board=self.board,
                players=self._walkers(seed),
                observer=observer,
                suppress_flow_events=True,
            )
            flow.kickoff(inputs=flow_inputs(seed))
            return flow.state

        opening = self._opening("live", "scripted", seed)
        return NextGame(
            "live", "scripted", opening, play, calls_llm=False, notice=notice
        )

    def _live(self) -> NextGame:
        seed = self.rng.randrange(1_000_000)
        provider = self.provider
        model = provider.settings.model

        def play(observer: Observer) -> GameState:
            try:
                game = play_agent_game(
                    seed,
                    self.board,
                    self._walkers(seed),
                    provider,
                    self.transcripts,
                    observer,
                )
            except (GameStopped, CallsStopped):
                # Nobody watching, or the server stopping: ends planned, not
                # failures, and the next live game may start at once.
                raise
            except Exception:
                self.cool_down.start()
                log.warning(
                    "A live game failed; no live game starts for the next %d minutes.",
                    COOL_DOWN_SECONDS // 60,
                )
                raise
            if game.transcript is not None:
                self.pool.add(game.transcript)
            # Before the BudgetExceeded branch, since LedgerUnwritable is one.
            if isinstance(game.failure, LedgerUnwritable):
                self._ledger_failed = True
                log.warning(
                    "%s\nNo live game starts until the server restarts.",
                    game.failure,
                )
                raise GameStopped(LEDGER_FAILED) from game.failure
            if isinstance(game.failure, BudgetExceeded):
                log.warning("A live game stopped at the ceiling: %s", game.failure)
                raise GameStopped(BUDGET_SPENT) from game.failure
            if game.failure is not None:
                self.cool_down.start()
                log.warning(
                    "%s\nNo live game starts for the next %d minutes.",
                    explain_failure(game.failure, provider.settings),
                    COOL_DOWN_SECONDS // 60,
                )
                raise GameStopped(AZURE_FAILED) from game.failure
            return game.state

        opening = self._opening("live", model, seed)
        return NextGame("live", model, opening, play, calls_llm=True)

    def _replay(self, recording: Recording, state: GameState, notice: str) -> NextGame:
        opening = game_event("replay", recording.played_by, state, self.board)

        def play(observer: Observer) -> GameState:
            return play_again(state, self.board, observer)

        return NextGame(
            "replay", recording.played_by, opening, play, calls_llm=False, notice=notice
        )
