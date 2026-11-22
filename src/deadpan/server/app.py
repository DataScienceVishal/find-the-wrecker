"""The live server's HTTP side: `GET /live` (the stream), `/status` and `/health`.

`uv run serve` starts it. Its settings come from the environment; the README
lists them with their defaults.
"""

import argparse
import asyncio
import contextlib
import json
import logging
import os
import random
import tempfile
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sse_starlette.sse import EventSourceResponse

from deadpan.game.board import load_board
from deadpan.game.state import GameConfig
from deadpan.llm.adapter import AzureProvider, Settings
from deadpan.llm.budget import SpendLedger
from deadpan.server.broadcast import Broadcast
from deadpan.server.games import Programme, ReplayPool
from deadpan.server.guards import DailyBook, StreamLimits, client_address

log = logging.getLogger(__name__)

# The site, and the two ports its development server has used.
ORIGINS = (
    "https://vishalkhan.me",
    "https://www.vishalkhan.me",
    "http://localhost:5173",
    "http://localhost:5180",
)
CLOSED_FOR_TODAY = "Live viewing is closed for today. It opens again at midnight UTC."
STREAMING_SAMPLE_SECONDS = 15
# How soon a browser reconnects after the ingress cuts a stream.
RECONNECT_MS = 1000


@dataclass(frozen=True)
class ServerSettings:
    players: Literal["agents", "scripted"] = "agents"
    live_enabled: bool = True
    live_games_per_day: int = 10
    streaming_hours: float = 3.0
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
            live_games_per_day=_number("LIVE_GAMES_PER_DAY", int, 10),
            streaming_hours=_number("STREAMING_HOURS_PER_DAY", float, 3.0),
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


def _number(name: str, kind: type, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return kind(raw)
    except ValueError:
        raise ValueError(f"{name} is {raw!r}, which is not a number.") from None


def prepare_data_dir(wanted: Path) -> tuple[Path, bool]:
    """Where the ledger, the daily book and saved games go, and whether that
    is the persistent share."""
    if wanted.is_dir() and _writable(wanted):
        return wanted, True
    log.warning(
        "No writable share at %s: the daily caps and the spend ledger reset on "
        "every restart, so live LLM games are refused.",
        wanted,
    )
    return Path(tempfile.mkdtemp(prefix="deadpan-data-")), False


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

    @classmethod
    def from_settings(cls, settings: ServerSettings) -> "ServerParts":
        board = load_board(GameConfig().map_path)
        data, persistent = prepare_data_dir(settings.data_dir)
        book = DailyBook(
            data / "live-today.json",
            settings.live_games_per_day,
            settings.streaming_hours,
        )
        ledger = SpendLedger(path=data / "deadpan-spend.json")
        provider = None
        if settings.players == "agents":
            try:
                provider = AzureProvider(Settings(), ledger)
            except RuntimeError as missing:
                log.warning("Live LLM games are off: %s", missing)
        transcripts = data / "transcripts"
        programme = Programme(
            players=settings.players,
            live_enabled=settings.live_enabled,
            board=board,
            book=book,
            pool=ReplayPool([Path("transcripts"), transcripts], board, random.Random()),
            provider=provider,
            ledger=ledger,
            persistent=persistent,
            transcripts=transcripts,
            rng=random.Random(),
        )
        return cls(
            settings=settings,
            broadcast=Broadcast(programme),
            book=book,
            limits=StreamLimits(),
            persistent=persistent,
            blocked=programme.blocked,
        )


def count_streaming(book: DailyBook, room, seconds: float) -> None:
    """Adds `seconds` if anyone was watching, then closes the room for the day
    once the hours are gone, or reopens it once a new day brings them back."""
    if room.viewers:
        book.add_streaming(seconds)
    if book.streaming_left() <= 0:
        if not room.closed:
            room.close_for_today(CLOSED_FOR_TODAY)
    elif room.closed:
        room.reopen()


async def _keep_count(parts: ServerParts) -> None:
    while True:
        await asyncio.sleep(STREAMING_SAMPLE_SECONDS)
        try:
            count_streaming(parts.book, parts.broadcast, STREAMING_SAMPLE_SECONDS)
        except Exception:
            # Uncounted, the daily hours would never run out.
            log.exception("Counting streaming time failed; trying again next time.")


def _address(request: Request) -> str:
    peer = request.client.host if request.client else None
    return client_address(request.headers, peer)


def _last_id(request: Request) -> int | None:
    raw = request.headers.get("last-event-id", "").strip()
    return int(raw) if raw.isdigit() else None


async def _one_event(kind: str, text: str) -> AsyncIterator[dict]:
    yield {"event": kind, "data": json.dumps({"text": text})}


async def _stream(
    parts: ServerParts, address: str, last_id: int | None
) -> AsyncIterator[dict]:
    # The slot is taken here, when the stream starts, not in the route: a
    # client gone before its stream starts never runs this generator, so a slot
    # taken earlier would never be given back. Nothing awaits between taking
    # it and the try that returns it.
    refusal = parts.limits.open(address)
    if refusal is not None:
        yield {"event": "closed", "data": json.dumps({"text": refusal})}
        return
    retry = {"retry": RECONNECT_MS}
    try:
        async with contextlib.aclosing(parts.broadcast.subscribe(last_id)) as events:
            async for event in events:
                yield {
                    "id": str(event.id),
                    "event": event.type,
                    "data": json.dumps(event.data),
                    **retry,
                }
                retry = {}
    finally:
        parts.limits.close(address)


def create_app(parts: ServerParts | None = None) -> FastAPI:
    if parts is None:
        parts = ServerParts.from_settings(ServerSettings.from_env())

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        parts.broadcast.start(asyncio.get_running_loop())
        counting = asyncio.create_task(_keep_count(parts))
        try:
            yield
        finally:
            counting.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await counting
            parts.broadcast.stop()

    app = FastAPI(title="Find the Wrecker", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(parts.settings.origins),
        allow_methods=["GET"],
        allow_headers=["Last-Event-ID"],
    )

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/status")
    async def status(request: Request) -> dict:
        return {
            "showing": parts.broadcast.showing,
            "viewers": parts.broadcast.viewers,
            "live_games_left_today": parts.book.games_left(),
            "streaming_minutes_left_today": int(parts.book.streaming_left() // 60),
            "live_blocked": parts.blocked(),
            "persistent": parts.persistent,
            "your_address": _address(request),
        }

    @app.get("/live")
    async def live(request: Request) -> EventSourceResponse:
        if parts.book.streaming_left() <= 0 or parts.broadcast.closed:
            return EventSourceResponse(_one_event("closed", CLOSED_FOR_TODAY))
        stream = _stream(parts, _address(request), _last_id(request))
        return EventSourceResponse(stream)

    return app


def serve() -> None:
    """`uv run serve`: the live server, on 127.0.0.1:8000 unless told otherwise."""
    parser = argparse.ArgumentParser(description="Run the Find the Wrecker server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(
        "deadpan.server.app:create_app", factory=True, host=args.host, port=args.port
    )
