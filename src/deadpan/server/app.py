"""The live server's HTTP side: `GET /live` (the stream), `/status` and `/health`.

`uv run serve` starts it. Its settings come from the environment;
docs/deploy.md lists them with their defaults.
"""

import argparse
import asyncio
import contextlib
import json
import logging
import os
import random
import re
import shutil
import tempfile
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from datetime import time as dt_time
from pathlib import Path
from typing import Literal

import anyio
import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sse_starlette.sse import EventSourceResponse

from deadpan.game.board import Board, load_board
from deadpan.game.state import GameConfig
from deadpan.llm.adapter import AzureProvider, Settings, env_number
from deadpan.llm.budget import SpendLedger
from deadpan.server.broadcast import Broadcast
from deadpan.server.events import LAYOUTS
from deadpan.server.games import COOL_DOWN_SECONDS, Programme, ReplayPool
from deadpan.server.guards import (
    MINUTES_PER_ADDRESS,
    CoolDown,
    DailyBook,
    StreamLimits,
    client_address,
)

log = logging.getLogger(__name__)

# The site; Vite's default development port; and 5180, where the portfolio's
# development server runs.
ORIGINS = (
    "https://vishalkhan.me",
    "https://www.vishalkhan.me",
    "http://localhost:5173",
    "http://localhost:5180",
)
CLOSED_FOR_TODAY = "Live viewing is closed for today. It opens again at midnight UTC."
STREAMING_SAMPLE_SECONDS = 15
LONGEST_SAMPLE_SECONDS = 60
# How soon a browser reconnects after the ingress cuts a stream.
RECONNECT_MS = 1000
# Sent with a refusal because the island, or the address's own streams, are
# full, either of which frees up within minutes. A page that never closes its
# EventSource then asks again that often, not every second, each time a
# request the app is billed for.
BUSY_RECONNECT_MS = 5 * 60_000
# A refusal that lasts the rest of the UTC day asks the browser back this long
# after midnight: the broadcast reopens at the first streaming sample of the
# new day, up to STREAMING_SAMPLE_SECONDS after it, later when samples run late.
RESET_MARGIN_MS = 60_000
# Once the server starts to stop, how long a stream is given to end before
# sse-starlette cancels it, which leaves its response unfinished.
STOPPING_GRACE_SECONDS = 5
# The spend ledger's name in the data folder.
LEDGER_FILE = "deadpan-spend.json"


@dataclass(frozen=True)
class ServerSettings:
    players: Literal["agents", "scripted"] = "agents"
    live_enabled: bool = True
    live_games_per_day: int = 10
    streaming_hours: float = 3.0
    streaming_minutes_per_address: float = MINUTES_PER_ADDRESS
    data_dir: Path = Path("/data")
    origins: tuple[str, ...] = ORIGINS

    @classmethod
    def from_env(cls) -> "ServerSettings":
        players = os.getenv("DEADPAN_PLAYERS", "agents")
        if players not in ("agents", "scripted"):
            raise ValueError(
                f"DEADPAN_PLAYERS is {players!r}; it must be agents or scripted."
            )
        origins = os.getenv("DEADPAN_ORIGINS", "")
        return cls(
            players=players,
            live_enabled=_flag("LIVE_GAMES_ENABLED", default=True),
            live_games_per_day=env_number("LIVE_GAMES_PER_DAY", int, 10),
            streaming_hours=env_number("STREAMING_HOURS_PER_DAY", float, 3.0),
            streaming_minutes_per_address=env_number(
                "STREAMING_MINUTES_PER_ADDRESS", float, MINUTES_PER_ADDRESS
            ),
            data_dir=Path(os.getenv("DEADPAN_DATA_DIR", "/data")),
            origins=tuple(o.strip() for o in origins.split(",") if o.strip())
            or ORIGINS,
        )


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    if raw.strip().lower() in ("true", "1"):
        return True
    if raw.strip().lower() in ("false", "0"):
        return False
    raise ValueError(f"{name} is {raw!r}; it must be true or false.")


def prepare_data_dir(wanted: Path) -> tuple[Path, bool]:
    """Where the ledger, the daily book and saved games go, and whether that
    is the persistent share."""
    if wanted.is_dir() and _writable(wanted):
        return wanted, True
    # mkdtemp's folder is private and its name unpredictable, so on a shared
    # machine nobody can plant recorded games, or a link, in it beforehand.
    fallback = Path(tempfile.mkdtemp(prefix="deadpan-data-"))
    log.warning(
        "No writable share at %s, so using %s, which is not persistent storage: "
        "live LLM games are refused.",
        wanted,
        fallback,
    )
    return fallback, False


def _remove_temporary(folder: Path) -> None:
    try:
        shutil.rmtree(folder)
    except OSError as problem:
        # A warning that names the folder, rather than a traceback at shutdown,
        # so that a folder this fails to remove can still be found and deleted.
        log.warning("Could not remove the temporary folder %s: %s", folder, problem)


def _writable(folder: Path) -> bool:
    probe = folder / ".deadpan-write-check"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        return False
    return True


@dataclass
class ServerParts:
    settings: ServerSettings
    broadcast: Broadcast
    book: DailyBook
    limits: StreamLimits
    persistent: bool
    blocked: Callable[[], str | None]
    recorded_games: Callable[[], int]
    # The folder prepare_data_dir made because no share was there, removed when
    # the server stops. None when the data is on the share.
    temporary_folder: Path | None = None

    @classmethod
    def from_settings(cls, settings: ServerSettings) -> "ServerParts":
        board = load_board(GameConfig().map_path)
        if board.name not in LAYOUTS:
            raise ValueError(
                f"The map {board.name!r} has no layout in events.LAYOUTS, "
                "so the page could not draw it."
            )
        share, persistent = prepare_data_dir(settings.data_dir)
        with contextlib.ExitStack() as undo:
            if not persistent:
                # Removed again if anything below fails, as a bad LLM_ setting
                # does, or a failed start leaves the folder behind.
                undo.callback(_remove_temporary, share)
            parts = cls._built(settings, board, share, persistent)
            undo.pop_all()
        return parts

    @classmethod
    def _built(
        cls, settings: ServerSettings, board: Board, share: Path, persistent: bool
    ) -> "ServerParts":
        book = DailyBook(
            share / "live-today.json",
            settings.live_games_per_day,
            settings.streaming_hours,
        )
        ledger = SpendLedger(path=share / LEDGER_FILE, missing_ok=False)
        if persistent and not ledger.path.exists():
            log.warning(
                "There is no spend ledger at %s, so live LLM games are off. On a "
                "new share, `serve --create-ledger` writes an empty one.",
                ledger.path,
            )
        provider = None
        if settings.players == "agents":
            azure = Settings()
            if azure.missing:
                log.warning(
                    "Live LLM games are off: %s not set. With "
                    "DEADPAN_PLAYERS=scripted the server plays free games, which "
                    "need no Azure.",
                    ", ".join(azure.missing),
                )
            else:
                provider = AzureProvider(azure, ledger)
        transcripts = share / "transcripts"
        # The image's own games are checked now, and the share's after the
        # port opens, however many live games it has saved by then.
        pool = ReplayPool([Path("transcripts")], board, random.Random())
        pool.add_later(transcripts)
        programme = Programme(
            players=settings.players,
            live_enabled=settings.live_enabled,
            board=board,
            book=book,
            pool=pool,
            provider=provider,
            ledger=ledger,
            persistent=persistent,
            transcripts=transcripts,
            rng=random.Random(),
            cool_down=CoolDown(share / "live-cool-down.json", COOL_DOWN_SECONDS),
        )
        return cls(
            settings=settings,
            broadcast=Broadcast(programme),
            book=book,
            limits=StreamLimits(
                minutes_per_address=settings.streaming_minutes_per_address
            ),
            persistent=persistent,
            blocked=programme.blocked,
            recorded_games=lambda: len(pool),
            temporary_folder=None if persistent else share,
        )


def count_streaming(
    book: DailyBook,
    broadcast: Broadcast,
    seconds: float,
    limits: StreamLimits | None = None,
) -> None:
    """Adds `seconds` if anyone was watching, and to each address watching,
    then closes the broadcast for the day once the hours are gone, or reopens
    it once a new day brings them back.

    The addresses watching when one reaches its minutes, or the day closes,
    are noted against the game being played, so that the server, not an id
    a client sends, decides who may come back to finish it.
    """
    game = broadcast.game_in_play
    if broadcast.viewers:
        book.add_streaming(seconds)
    if limits is not None:
        limits.let_finish(limits.add_watching(seconds), game)
    if book.streaming_left() <= 0:
        if not broadcast.closed:
            if limits is not None:
                limits.let_finish(limits.watching(), game)
            broadcast.close_for_today(CLOSED_FOR_TODAY)
    elif broadcast.closed:
        broadcast.reopen()


async def keep_counting(
    book: DailyBook,
    broadcast: Broadcast,
    clock: Callable[[], float] = time.monotonic,
    limits: StreamLimits | None = None,
) -> None:
    last = clock()
    while True:
        await asyncio.sleep(STREAMING_SAMPLE_SECONDS)
        # A sample runs late when /status requests fill the thread pool, so it
        # counts the time that has passed, not the interval it was set for.
        # count_streaming sees the viewers only at the sample, so one long gap
        # counts no more than LONGEST_SAMPLE_SECONDS.
        now = clock()
        seconds, last = min(now - last, LONGEST_SAMPLE_SECONDS), now
        try:
            # In a thread: the count is written to the share, which can stall.
            await asyncio.to_thread(count_streaming, book, broadcast, seconds, limits)
        except Exception:
            # Uncounted, the daily hours would never run out.
            log.exception("Counting streaming time failed; trying again next time.")


async def _stop_with_server(broadcast: Broadcast, stopping: anyio.Event) -> None:
    """Stops the broadcast, which ends every open stream properly, as soon as
    sse-starlette sets `stopping`.

    uvicorn runs the lifespan's shutdown only after every connection has
    closed, so a stream left to end there is cut off by sse-starlette first.
    """
    await stopping.wait()
    # In a thread: stop() goes on to wait for the game thread, and the loop has
    # to keep running meanwhile to hand each stream the end stop() queued.
    await asyncio.to_thread(broadcast.stop)


def _status(parts: ServerParts, address: str) -> dict:
    return {
        "players": parts.settings.players,
        "recorded_games": parts.recorded_games(),
        "showing": parts.broadcast.showing,
        "viewers": parts.broadcast.viewers,
        "live_games_left_today": parts.book.games_left(),
        "streaming_minutes_left_today": int(parts.book.streaming_left() // 60),
        "live_blocked": parts.blocked(),
        "persistent": parts.persistent,
        "your_address": address,
    }


def _address(request: Request) -> str:
    peer = request.client.host if request.client else None
    return client_address(request.headers.getlist("x-forwarded-for"), peer)


def _last_id(request: Request) -> int | None:
    raw = request.headers.get("last-event-id", "").strip()
    # isdigit() would pass "²", which is how Starlette decodes the header byte
    # 0xb2, and int() raises on that, as it does on more than 4,300 digits. An
    # id counts up from a start time in milliseconds, so 20 digits is plenty.
    return int(raw) if re.fullmatch(r"[0-9]{1,20}", raw) else None


def until_reset_ms(now: datetime | None = None) -> int:
    """Milliseconds until RESET_MARGIN_MS past the next midnight UTC, when
    the day's limits start again."""
    now = now or datetime.now(UTC)
    midnight = datetime.combine(now.date() + timedelta(days=1), dt_time(), UTC)
    return int((midnight - now) / timedelta(milliseconds=1)) + RESET_MARGIN_MS


def _closed(text: str, retry_ms: int) -> dict:
    return {"event": "closed", "data": json.dumps({"text": text}), "retry": retry_ms}


async def _only(event: dict) -> AsyncIterator[dict]:
    yield event


async def _stream(
    parts: ServerParts, address: str, last_id: int | None, past: str | None
) -> AsyncIterator[dict]:
    """The events of one stream. `past` is the refusal of a reconnect past a
    limit, which may only finish the game its address was seen watching, and
    then ends with that game."""
    # The slot is taken here, when the stream starts, not in the route: a
    # client gone before its stream starts never runs this generator, so a slot
    # taken earlier would never be given back. Nothing awaits between taking
    # it and the try that returns it.
    refusal = parts.limits.open(address)
    if refusal is not None:
        yield _closed(refusal, BUSY_RECONNECT_MS)
        return
    finishing = past is not None
    retry = {"retry": RECONNECT_MS}
    try:
        game = parts.broadcast.game_in_play
        if finishing and not parts.limits.start_finishing(address, game):
            finishing = False
            yield _closed(past, until_reset_ms())
            return
        async with contextlib.aclosing(parts.broadcast.subscribe(last_id)) as events:
            async for event in events:
                if event.type == "closed":
                    # The day has closed: a page that never closes its stream
                    # asks again after midnight, not every second until then.
                    retry = {"retry": until_reset_ms()}
                yield {
                    "id": str(event.id),
                    "event": event.type,
                    "data": json.dumps(event.data),
                    **retry,
                }
                retry = {}
                if finishing and event.type == "end":
                    return
    finally:
        if finishing:
            parts.limits.stop_finishing(address)
        parts.limits.close(address)


def create_app(parts: ServerParts | None = None) -> FastAPI:
    if parts is None:
        parts = ServerParts.from_settings(ServerSettings.from_env())
    # Every stream's response shares this one event, where sse-starlette's own
    # examples make one per response, so that a single task can act on it.
    stopping = anyio.Event()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        parts.broadcast.start(asyncio.get_running_loop())
        counting = asyncio.create_task(
            keep_counting(parts.book, parts.broadcast, limits=parts.limits)
        )
        ending = asyncio.create_task(_stop_with_server(parts.broadcast, stopping))
        try:
            yield
        finally:
            for task in (counting, ending):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            # With no stream open nothing sets `stopping`, so this stop is
            # still needed. It goes to a thread as well, so that its wait for
            # the game thread does not hold up the loop.
            await asyncio.to_thread(parts.broadcast.stop)
            if parts.temporary_folder is not None:
                _remove_temporary(parts.temporary_folder)

    # The page needs none of FastAPI's documentation pages, and they would show
    # anyone the server's routes and parameters.
    app = FastAPI(
        title="Find the Wrecker",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(parts.settings.origins),
        allow_methods=["GET"],
        allow_headers=["Last-Event-ID"],
    )

    @app.get("/health")
    async def health() -> JSONResponse:
        # A liveness probe on this restarts the replica if the game thread dies.
        if not parts.broadcast.alive:
            return JSONResponse({"status": "the game thread is not running"}, 503)
        return JSONResponse({"status": "ok"})

    @app.get("/status")
    async def status(request: Request) -> dict:
        # In a thread: the guards read the spend ledger from the share.
        return await asyncio.to_thread(_status, parts, _address(request))

    @app.get("/live")
    async def live(request: Request) -> EventSourceResponse:
        address, last_id = _address(request), _last_id(request)
        if parts.book.streaming_left() <= 0 or parts.broadcast.closed:
            refusal = CLOSED_FOR_TODAY
        else:
            refusal = parts.limits.used_up(address)
        # The browser of a viewer cut off by the ingress is back a second later
        # with the last id it saw. Past a limit, it goes on only if the server
        # saw its address watching this game, which _stream checks.
        if refusal is not None and not parts.broadcast.in_play(last_id):
            return EventSourceResponse(_only(_closed(refusal, until_reset_ms())))
        stream = _stream(parts, address, last_id, refusal)
        return EventSourceResponse(
            stream,
            shutdown_event=stopping,
            shutdown_grace_period=STOPPING_GRACE_SECONDS,
        )

    return app


def create_ledger(data_dir: Path) -> Path:
    """Writes an empty spend ledger into `data_dir`, which must already be
    there: on the server it is the share's mount point, and a folder made in
    its place would look like a mounted share to the next start."""
    if not data_dir.is_dir():
        raise SystemExit(
            f"{data_dir} is not a folder, so no ledger was written. "
            "Mount the share there first, or set DEADPAN_DATA_DIR."
        )
    ledger = SpendLedger(path=data_dir / LEDGER_FILE, missing_ok=False)
    try:
        ledger.create()
    except OSError as refused:
        raise SystemExit(str(refused)) from None
    return ledger.path


def serve() -> None:
    """`uv run serve`: the live server, on 127.0.0.1:8000 unless told otherwise."""
    parser = argparse.ArgumentParser(description="Run the Find the Wrecker server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=env_number("PORT", int, 8000))
    parser.add_argument(
        "--create-ledger",
        action="store_true",
        help=(
            "write an empty spend ledger into DEADPAN_DATA_DIR, for a share that "
            "has never held one, and exit without serving"
        ),
    )
    args = parser.parse_args()
    if args.create_ledger:
        path = create_ledger(ServerSettings.from_env().data_dir)
        print(f"Wrote an empty spend ledger to {path}.")
        return
    logging.basicConfig(level=logging.INFO)
    # At INFO httpx logs the URL of every request it sends, and for a call to
    # Azure that URL names the resource.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    uvicorn.run(
        "deadpan.server.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        # On Container Apps the log goes to Log Analytics, which bills by the
        # GB, and an access log line carries a request's whole path and query.
        access_log=False,
    )
