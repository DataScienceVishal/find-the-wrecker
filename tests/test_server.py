import asyncio
import json
import logging
import re
import shutil
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import anyio
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from helpers import Calendar
from programmes import Paused, Stub, scripted_game
from sse_starlette.sse import AppStatus
from test_games import a_scripted_transcript, programme

from deadpan.server.app import (
    BUSY_RECONNECT_MS,
    CLOSED_FOR_TODAY,
    RECONNECT_MS,
    ServerParts,
    ServerSettings,
    count_streaming,
    create_app,
    keep_counting,
    prepare_data_dir,
    serve,
    until_reset_ms,
)
from deadpan.server.broadcast import NO_WAIT, Broadcast
from deadpan.server.games import NO_LEDGER, NO_LEDGER_FILE
from deadpan.server.guards import DailyBook, StreamLimits

REPO = Path(__file__).parent.parent


def parts_for(tmp_path, hours=3.0, game=scripted_game):
    return ServerParts(
        settings=ServerSettings(),
        broadcast=Broadcast(Stub(game), NO_WAIT, stop_after=1),
        book=DailyBook(
            tmp_path / "today.json", games_per_day=10, streaming_hours=hours
        ),
        limits=StreamLimits(),
        persistent=True,
        blocked=lambda: None,
        recorded_games=lambda: 11,
    )


def fields_in(body):
    """Each event's fields as sent, such as its id, event, data and retry."""
    found = []
    for block in body.replace("\r\n", "\n").split("\n\n"):
        lines = [line for line in block.splitlines() if not line.startswith(":")]
        fields = dict(line.split(": ", 1) for line in lines if ": " in line)
        if "event" in fields:
            found.append(fields)
    return found


def events_in(body):
    return [(fields["event"], json.loads(fields["data"])) for fields in fields_in(body)]


def open_live(client, app, headers=(), leave=None):
    """Starts GET /live straight through the app, on the TestClient's event
    loop, and returns its future and the ASGI messages the app sends. Setting
    `leave` disconnects the viewer, as the ingress does when it cuts a stream.

    TestClient re-encodes every header value as UTF-8, so through it the byte
    0xb2 arrives as "Â²"; uvicorn passes a header's bytes on as they came.
    """
    sent = []
    asked = False

    async def receive():
        nonlocal asked
        if not asked:
            asked = True
            return {"type": "http.request", "body": b"", "more_body": False}
        if leave is None:
            # This viewer never leaves, so only the server can end the stream.
            await anyio.sleep_forever()
        while not leave.is_set():
            await anyio.sleep(0.01)
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/live",
        "headers": list(headers),
        "query_string": b"",
        "client": ("203.0.113.9", 4000),
    }
    return client.portal.start_task_soon(app, scope, receive, send), sent


def body_of(sent):
    chunks = [m.get("body", b"") for m in sent if m["type"] == "http.response.body"]
    return b"".join(chunks).decode()


class Room:
    """Stands in for the broadcast where only its viewers and its closing matter."""

    game_in_play = None

    def __init__(self, viewers):
        self.viewers = viewers
        self.closed_with = None

    @property
    def closed(self):
        return self.closed_with is not None

    def close_for_today(self, text):
        self.closed_with = text

    def reopen(self):
        self.closed_with = None


def test_a_stream_carries_one_whole_game(tmp_path):
    with TestClient(create_app(parts_for(tmp_path))) as client:
        response = client.get("/live", headers={"origin": "https://vishalkhan.me"})
    kinds = [kind for kind, _ in events_in(response.text)]
    assert kinds[0] == "game"
    assert kinds[-1] == "end"
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["access-control-allow-origin"] == "https://vishalkhan.me"


def test_only_the_sites_origins_get_cors_headers(tmp_path):
    with TestClient(create_app(parts_for(tmp_path))) as client:
        foreign = client.get("/health", headers={"origin": "https://example.com"})
        preflight = client.options(
            "/live",
            headers={
                "origin": "https://www.vishalkhan.me",
                "access-control-request-method": "GET",
                "access-control-request-headers": "last-event-id",
            },
        )
    assert "access-control-allow-origin" not in foreign.headers
    assert preflight.status_code == 200
    assert "last-event-id" in preflight.headers["access-control-allow-headers"].lower()


def test_a_fourth_stream_from_one_address_is_closed(tmp_path):
    parts = parts_for(tmp_path)
    for _ in range(3):
        parts.limits.open("testclient")
    with TestClient(create_app(parts)) as client:
        [(kind, payload)] = events_in(client.get("/live").text)
    assert kind == "closed"
    assert "3 streams" in payload["text"]


def test_a_stream_that_never_starts_holds_no_slot(tmp_path):
    # A client that disconnects before its stream starts must not keep one of
    # one of its address's slots, or a few such visits lock the address out.
    parts = parts_for(tmp_path)
    live = next(r.endpoint for r in create_app(parts).routes if r.path == "/live")
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/live",
        "headers": [],
        "query_string": b"",
        "client": ("203.0.113.9", 4000),
    }
    asyncio.run(live(Request(scope)))
    opened = [parts.limits.open("203.0.113.9") for _ in range(3)]
    assert opened == [None, None, None]


def test_after_the_days_hours_no_stream_opens(tmp_path):
    parts = parts_for(tmp_path, hours=1.0)
    parts.book.add_streaming(3600)
    with TestClient(create_app(parts)) as client:
        body = client.get("/live").text
    assert events_in(body) == [("closed", {"text": CLOSED_FOR_TODAY})]


def test_closed_asks_the_browser_back_just_after_midnight_utc(tmp_path):
    parts = parts_for(tmp_path, hours=1.0)
    parts.book.add_streaming(3600)
    with TestClient(create_app(parts)) as client:
        latest = until_reset_ms()
        [closed] = fields_in(client.get("/live").text)
        earliest = until_reset_ms()
    assert closed["event"] == "closed"
    assert earliest <= int(closed["retry"]) <= latest


def test_a_closed_sent_part_way_through_a_stream_also_waits_for_the_reset(tmp_path):
    game = Paused()
    parts = parts_for(tmp_path, game=game)
    # No stop_after here: that would end the streams before the day closes.
    parts = ServerParts(**{**vars(parts), "broadcast": Broadcast(Stub(game), NO_WAIT)})
    app = create_app(parts)
    with TestClient(app) as client:
        latest = until_reset_ms()
        watching, sent = open_live(client, app)
        assert game.half_time.wait(10)
        parts.broadcast.close_for_today(CLOSED_FOR_TODAY)
        game.go_on.set()
        watching.result(timeout=10)
        earliest = until_reset_ms()
    closed = [
        fields for fields in fields_in(body_of(sent)) if fields["event"] == "closed"
    ]
    assert closed, "no closed event reached the stream"
    assert earliest <= int(closed[0]["retry"]) <= latest


@pytest.mark.parametrize(
    ("limits", "text"),
    [(StreamLimits(in_all=1), "island is full"), (StreamLimits(), "3 streams")],
    ids=["island-full", "address-full"],
)
def test_a_refused_stream_asks_the_browser_back_in_minutes(tmp_path, limits, text):
    parts = parts_for(tmp_path)
    parts.limits = limits
    for _ in range(3):
        limits.open("testclient")
    with TestClient(create_app(parts)) as client:
        [refused] = fields_in(client.get("/live").text)
    assert text in json.loads(refused["data"])["text"]
    assert int(refused["retry"]) == BUSY_RECONNECT_MS
    assert 60_000 <= BUSY_RECONNECT_MS <= 10 * 60_000


def test_the_reset_is_a_minute_past_midnight_utc():
    late = datetime(2026, 11, 23, 23, 59, 30, tzinfo=UTC)
    assert until_reset_ms(late) == 90_000
    assert until_reset_ms(datetime(2026, 11, 23, tzinfo=UTC)) == 86_460_000


@pytest.mark.parametrize(
    "last_id",
    [b"not a number", b"\xb2", b"1" * 4301],
    ids=["words", "superscript-two", "4301-digits"],
)
def test_a_bad_last_event_id_gets_the_whole_game(tmp_path, last_id):
    app = create_app(parts_for(tmp_path))
    with TestClient(app) as client:
        watching, sent = open_live(client, app, [(b"last-event-id", last_id)])
        watching.result(timeout=10)
    assert sent[0]["status"] == 200
    assert events_in(body_of(sent))[0][0] == "game"


def test_a_last_event_id_from_the_game_resumes_after_that_event(tmp_path):
    with TestClient(create_app(parts_for(tmp_path))) as client:
        whole = client.get("/live").text
        third = re.findall(r"^id: (\d+)", whole, re.MULTILINE)[2]
        rest = client.get("/live", headers={"last-event-id": third}).text
    assert events_in(rest) == events_in(whole)[3:]


def until(happened, seconds=10):
    deadline = time.monotonic() + seconds
    while not happened():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def test_a_stream_dropped_mid_game_resumes_over_http(tmp_path):
    # The game holds after tick 1, where the viewer is cut off, and again after
    # tick 2, played while nobody watched, where the browser comes back.
    game = Paused(1, 2)
    parts = parts_for(tmp_path, game=game)
    app = create_app(parts)
    with TestClient(app) as client:
        cut = threading.Event()
        watching, sent = open_live(client, app, leave=cut)
        assert game.at[1].wait(10)
        assert until(lambda: "event: tick" in body_of(sent))
        cut.set()
        watching.result(timeout=10)
        before = fields_in(body_of(sent))
        slots = [parts.limits.open("203.0.113.9") for _ in range(3)]
        for _ in range(3):
            parts.limits.close("203.0.113.9")
        viewers = parts.broadcast.viewers
        game.go[1].set()
        assert game.at[2].wait(10)
        last = [(b"last-event-id", before[-1]["id"].encode())]
        resumed, again = open_live(client, app, last)
        game.go[2].set()
        resumed.result(timeout=10)
    after = fields_in(body_of(again))
    ids = [int(fields["id"]) for fields in before + after]
    assert ids == list(range(ids[0], ids[0] + len(ids)))
    kinds = [fields["event"] for fields in before + after]
    assert (kinds.count("game"), kinds[-1]) == (1, "end")
    assert after[0]["event"] == "tick"
    # The dropped stream gave its slot back, and left the room empty.
    assert (slots, viewers) == ([None, None, None], 0)
    assert before[0]["retry"] == after[0]["retry"] == str(RECONNECT_MS)


def test_status_reports_the_guards_and_the_address_it_sees(tmp_path):
    with TestClient(create_app(parts_for(tmp_path))) as client:
        status = client.get(
            "/status", headers={"x-forwarded-for": "6.6.6.6, 203.0.113.9"}
        ).json()
    assert status == {
        "players": "agents",
        "recorded_games": 11,
        "showing": "idle",
        "viewers": 0,
        "live_games_left_today": 10,
        "streaming_minutes_left_today": 180,
        "live_blocked": None,
        "persistent": True,
        "your_address": "203.0.113.9",
    }


def forwarded_for(address):
    return [(b"x-forwarded-for", address.encode())]


def test_one_address_cannot_use_up_the_days_streaming(tmp_path):
    game = Paused()
    parts = parts_for(tmp_path, game=game)
    parts.broadcast = Broadcast(Stub(game, scripted_game), NO_WAIT)
    app = create_app(parts)
    with TestClient(app) as client:
        looping, _ = open_live(client, app, forwarded_for("203.0.113.50"))
        assert game.half_time.wait(10)
        count_streaming(parts.book, parts.broadcast, 1800, parts.limits)
        refused = client.get("/live", headers={"x-forwarded-for": "203.0.113.50"})
        other, theirs = open_live(client, app, forwarded_for("198.51.100.7"))
        assert until(lambda: "event:" in body_of(theirs))
        left = parts.book.streaming_left()
        parts.broadcast.close_for_today(CLOSED_FOR_TODAY)
        game.go_on.set()
        looping.result(timeout=10)
        other.result(timeout=10)
    [closed] = fields_in(refused.text)
    assert closed["event"] == "closed"
    assert "30 minutes today" in json.loads(closed["data"])["text"]
    assert int(closed["retry"]) > BUSY_RECONNECT_MS
    assert events_in(body_of(theirs))[0][0] == "game"
    assert left == 3 * 3600 - 1800


def last_id_header(sent):
    return [(b"last-event-id", fields_in(body_of(sent))[-1]["id"].encode())]


def test_a_reconnect_in_the_days_last_game_is_let_in_to_see_its_end(tmp_path):
    game = Paused()
    parts = parts_for(tmp_path, game=game)
    parts.broadcast = Broadcast(Stub(game), NO_WAIT)
    app = create_app(parts)
    with TestClient(app) as client:
        cut = threading.Event()
        watching, sent = open_live(client, app, leave=cut)
        assert game.half_time.wait(10)
        assert until(lambda: "event: tick" in body_of(sent))
        # The sample that uses up the day's hours, with this viewer watching.
        count_streaming(parts.book, parts.broadcast, 3 * 3600, parts.limits)
        cut.set()
        watching.result(timeout=10)
        last = last_id_header(sent)
        resumed, again = open_live(client, app, last)
        # An id read off another stream, from an address that was not watching.
        guessed = client.get("/live", headers=dict(last))
        game.go_on.set()
        resumed.result(timeout=10)
    kinds = [kind for kind, _ in events_in(body_of(again))]
    assert kinds[-1] == "end"
    assert "notice" not in kinds
    assert events_in(guessed.text) == [("closed", {"text": CLOSED_FOR_TODAY})]


def test_an_address_past_its_minutes_finishes_the_game_it_watches_and_no_more(
    tmp_path,
):
    first, second = Paused(), Paused()
    parts = parts_for(tmp_path, game=first)
    parts.broadcast = Broadcast(Stub(first, second), NO_WAIT)
    # 192.0.2.77 used its minutes in an earlier game.
    parts.limits.open("192.0.2.77")
    parts.limits.add_watching(1800)
    parts.limits.close("192.0.2.77")
    app = create_app(parts)
    address = forwarded_for("203.0.113.50")
    with TestClient(app) as client:
        other, theirs = open_live(client, app, forwarded_for("198.51.100.7"))
        cut = threading.Event()
        watching, sent = open_live(client, app, address, leave=cut)
        assert first.half_time.wait(10)
        assert until(lambda: "event: tick" in body_of(sent))
        count_streaming(parts.book, parts.broadcast, 1800, parts.limits)
        cut.set()
        watching.result(timeout=10)
        last = last_id_header(sent)
        guessed = client.get(
            "/live", headers={"x-forwarded-for": "192.0.2.77", **dict(last)}
        )
        resumed, again = open_live(client, app, address + last)
        assert until(lambda: parts.broadcast.viewers == 2)
        twice = client.get("/live", headers=dict(address + last))
        first.go_on.set()
        resumed.result(timeout=10)
        assert second.half_time.wait(10)
        after = client.get("/live", headers=dict(address + last))
        parts.broadcast.close_for_today(CLOSED_FOR_TODAY)
        second.go_on.set()
        other.result(timeout=10)
    used_up = "30 minutes today"
    assert used_up in events_in(guessed.text)[0][1]["text"]
    assert used_up in events_in(twice.text)[0][1]["text"]
    kinds = [kind for kind, _ in events_in(body_of(again))]
    assert (kinds.count("game"), kinds[-1]) == (0, "end")
    # The broadcast went on into the next game without that stream.
    assert [kind for kind, _ in events_in(body_of(theirs))].count("game") == 2
    assert used_up in events_in(after.text)[0][1]["text"]


def test_cold_start_visitors_behind_the_activator_each_get_a_stream(tmp_path):
    # On the first request after scale-to-zero, the activator's address is the
    # last X-Forwarded-For entry, after the visitor's.
    game = Paused()
    app = create_app(parts_for(tmp_path, game=game))
    via = "100.100.0.7"
    with TestClient(app) as client:
        streams = [
            open_live(
                client, app, [(b"x-forwarded-for", f"198.51.100.{n}, {via}".encode())]
            )
            for n in (1, 2, 3, 4)
        ]
        assert game.half_time.wait(10)
        bodies = [sent for _, sent in streams]
        assert until(lambda: all("event:" in body_of(sent) for sent in bodies))
        status = client.get(
            "/status", headers={"x-forwarded-for": f"203.0.113.50, {via}"}
        ).json()
        game.go_on.set()
        for watching, _ in streams:
            watching.result(timeout=10)
    assert [events_in(body_of(sent))[0][0] for sent in bodies] == ["game"] * 4
    assert status["your_address"] == "203.0.113.50"


def test_status_answers_with_a_ledger_that_parses_but_lacks_its_counts(tmp_path):
    (tmp_path / "spend.json").write_text(
        json.dumps({"total": {}, "projects": {}}), encoding="utf-8"
    )
    parts = parts_for(tmp_path)
    parts.blocked = programme(tmp_path).blocked
    with TestClient(create_app(parts), raise_server_exceptions=False) as client:
        status = client.get("/status")
    assert status.status_code == 200
    assert status.json()["live_blocked"] == NO_LEDGER


def test_a_status_flood_logs_the_ledger_failure_once(tmp_path, caplog):
    # Each line names the ledger's path and what is wrong with it, and the
    # Log Analytics workspace the server's log goes to has a daily cap.
    (tmp_path / "spend.json").write_text("{", encoding="utf-8")
    chosen = programme(tmp_path)
    parts = parts_for(tmp_path)
    parts.blocked = chosen.blocked
    with (
        caplog.at_level(logging.INFO, logger="deadpan.server.games"),
        TestClient(create_app(parts)) as client,
    ):
        for _ in range(100):
            client.get("/status")
        chosen.ledger.path.write_text('{"total": ', encoding="utf-8")
        client.get("/status")
        chosen.ledger.path.unlink()
        chosen.ledger.record(1, 1)
        client.get("/status")
    # Once for each problem as it begins, and once when it is over.
    lines = [(r.levelname, "bytes" in r.getMessage()) for r in caplog.records]
    assert lines == [("WARNING", True), ("WARNING", True), ("INFO", False)]
    assert "can be read again" in caplog.records[-1].getMessage()


def test_the_address_is_read_from_every_forwarded_header_line(tmp_path):
    lines = [("x-forwarded-for", "6.6.6.6"), ("x-forwarded-for", "203.0.113.9")]
    with TestClient(create_app(parts_for(tmp_path))) as client:
        status = client.get("/status", headers=lines).json()
    assert status["your_address"] == "203.0.113.9"


def test_counting_streaming_time_closes_the_day_and_a_new_day_reopens_it(tmp_path):
    calendar = Calendar()
    book = DailyBook(
        tmp_path / "today.json", games_per_day=10, streaming_hours=1.0, today=calendar
    )
    room = Room(viewers=1)
    count_streaming(book, room, 1800)
    assert room.closed_with is None
    count_streaming(book, room, 1800)
    assert room.closed_with == CLOSED_FOR_TODAY
    calendar.day = "2026-11-23"
    room.viewers = 0
    count_streaming(book, room, 15)
    assert room.closed_with is None
    assert book.streaming_left() == 3600


class Added:
    """Stands in for the daily book, keeping each amount of streaming added."""

    def __init__(self):
        self.seconds = []

    def add_streaming(self, seconds):
        self.seconds.append(seconds)

    def streaming_left(self):
        return 3600.0


def test_a_late_sample_counts_the_time_since_the_last_one(monkeypatch):
    monkeypatch.setattr("deadpan.server.app.STREAMING_SAMPLE_SECONDS", 0.001)
    # Counting starts at 1000 s. The first sample runs 40 s later, as one can
    # when /status requests fill the thread pool, and the next 500 s after it.
    readings = [1000.0, 1040.0, 1540.0]
    book = Added()

    def clock():
        return readings.pop(0) if len(readings) > 1 else readings[0]

    async def two_samples():
        counting = asyncio.create_task(keep_counting(book, Room(viewers=1), clock))
        while len(book.seconds) < 2:
            await asyncio.sleep(0.01)
        counting.cancel()

    asyncio.run(asyncio.wait_for(two_samples(), timeout=10))
    assert book.seconds[:2] == [40.0, 60.0]


def test_settings_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("DEADPAN_PLAYERS", "scripted")
    monkeypatch.setenv("LIVE_GAMES_ENABLED", "False")
    monkeypatch.setenv("LIVE_GAMES_PER_DAY", "4")
    monkeypatch.setenv("STREAMING_HOURS_PER_DAY", "1.5")
    monkeypatch.setenv("STREAMING_MINUTES_PER_ADDRESS", "0")
    monkeypatch.setenv("DEADPAN_ORIGINS", "https://a.example, https://b.example")
    settings = ServerSettings.from_env()
    assert (
        settings.players,
        settings.live_enabled,
        settings.live_games_per_day,
        settings.streaming_hours,
        settings.streaming_minutes_per_address,
    ) == ("scripted", False, 4, 1.5, 0)
    assert ServerSettings().streaming_minutes_per_address == 30
    assert settings.origins == ("https://a.example", "https://b.example")


@pytest.mark.parametrize(
    ("name", "value", "read"),
    [
        ("DEADPAN_PLAYERS", "robots", ServerSettings.from_env),
        ("LIVE_GAMES_ENABLED", "maybe", ServerSettings.from_env),
        ("LIVE_GAMES_PER_DAY", "ten", ServerSettings.from_env),
        ("STREAMING_MINUTES_PER_ADDRESS", "-5", ServerSettings.from_env),
        # serve() reads PORT for uvicorn, before there is any app, and fails
        # while it builds its argument parser.
        ("PORT", "ten", serve),
    ],
)
def test_a_bad_setting_stops_the_server_with_its_name(monkeypatch, name, value, read):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        read()


def started_server(monkeypatch):
    """Runs serve() as far as uvicorn.run, and returns the options it gave."""
    given = {}
    monkeypatch.setattr(
        "deadpan.server.app.uvicorn.run", lambda *args, **options: given.update(options)
    )
    monkeypatch.setattr("sys.argv", ["serve"])
    monkeypatch.delenv("PORT", raising=False)
    serve()
    return given


def test_serve_writes_no_access_log(monkeypatch):
    # uvicorn writes one unless told not to.
    assert started_server(monkeypatch).get("access_log", True) is False


def test_serve_keeps_httpx_from_logging_each_request(monkeypatch, caplog):
    # caplog puts the logger's level back afterwards, so serve() setting it
    # here does not reach the other tests.
    caplog.set_level(logging.NOTSET, logger="httpx")
    started_server(monkeypatch)
    assert logging.getLogger("httpx").level == logging.WARNING


def test_without_the_share_the_server_uses_a_temporary_folder(
    tmp_path, caplog, monkeypatch
):
    # mkdtemp then makes both fallback folders below inside tmp_path, so none
    # is left in the real TMPDIR, even when an assertion fails part way.
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    assert prepare_data_dir(tmp_path) == (tmp_path, True)
    with caplog.at_level(logging.WARNING):
        folder, persistent = prepare_data_dir(tmp_path / "no-share-here")
    assert persistent is False
    assert folder.is_dir()
    assert str(folder) in caplog.text
    # Private and unpredictable: on a shared machine nobody else can plant
    # files there, or a link, before the server starts.
    assert folder.stat().st_mode & 0o077 == 0
    assert prepare_data_dir(tmp_path / "no-share-here")[0] != folder
    assert folder.parent == tmp_path


def test_the_temporary_folder_goes_when_the_server_stops_and_a_share_stays(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(REPO)
    temporary = tmp_path / "tmp"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    share = tmp_path / "share"
    share.mkdir()
    (share / "keep.txt").write_text("mine", encoding="utf-8")
    for data_dir in (share, tmp_path / "no-share-here"):
        settings = ServerSettings(players="scripted", data_dir=data_dir)
        with TestClient(create_app(ServerParts.from_settings(settings))):
            pass
    assert list(temporary.iterdir()) == []
    assert (share / "keep.txt").read_text(encoding="utf-8") == "mine"


def test_a_start_that_fails_on_a_bad_setting_leaves_no_temporary_folder(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(REPO)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv("LLM_PRICE_INPUT_PER_M", "nan")
    settings = ServerSettings(data_dir=tmp_path / "no-share-here")
    with pytest.raises(ValueError, match="LLM_PRICE_INPUT_PER_M"):
        ServerParts.from_settings(settings)
    assert list(tmp_path.iterdir()) == []


def test_without_azure_the_warning_names_the_servers_own_setting(
    tmp_path, monkeypatch, caplog
):
    monkeypatch.chdir(REPO)
    with caplog.at_level(logging.WARNING, logger="deadpan.server.app"):
        ServerParts.from_settings(ServerSettings(data_dir=tmp_path))
    assert "AZURE_OPENAI_ENDPOINT" in caplog.text
    assert "DEADPAN_PLAYERS=scripted" in caplog.text
    assert "--agents" not in caplog.text


def test_the_image_pins_both_base_images_by_digest():
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")
    bases = re.findall(r"^FROM (\S+)", dockerfile, re.MULTILINE)
    assert len(bases) == 2
    for base in bases:
        assert re.search(r"@sha256:[0-9a-f]{64}$", base), base


@pytest.mark.parametrize(
    "path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"]
)
def test_no_api_documentation_is_served(tmp_path, path):
    assert TestClient(create_app(parts_for(tmp_path))).get(path).status_code == 404


def test_health_fails_while_the_game_thread_is_not_running(tmp_path):
    assert TestClient(create_app(parts_for(tmp_path))).get("/health").status_code == 503
    with TestClient(create_app(parts_for(tmp_path))) as client:
        assert client.get("/health").status_code == 200


def test_a_map_with_no_layout_stops_the_server_at_start(tmp_path, monkeypatch):
    monkeypatch.chdir(REPO)
    monkeypatch.setattr("deadpan.server.app.LAYOUTS", {})
    with pytest.raises(ValueError, match="rock-light"):
        ServerParts.from_settings(ServerSettings(players="scripted", data_dir=tmp_path))


def with_azure(monkeypatch):
    # Made-up settings: nothing here plays a game, so nothing is sent.
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://example.invalid/openai/v1/")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test")
    monkeypatch.setenv("LLM_PRICE_INPUT_PER_M", "0.25")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_PER_M", "2.0")


def test_a_share_with_no_ledger_takes_no_live_game_until_one_is_created(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(REPO)
    with_azure(monkeypatch)
    parts = ServerParts.from_settings(ServerSettings(data_dir=tmp_path))
    assert parts.blocked() == NO_LEDGER_FILE
    monkeypatch.setenv("DEADPAN_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["serve", "--create-ledger"])
    serve()
    assert "deadpan-spend.json" in capsys.readouterr().out
    assert parts.blocked() is None
    ledger = json.loads((tmp_path / "deadpan-spend.json").read_text(encoding="utf-8"))
    assert ledger["total"] == {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}


def test_creating_a_ledger_refuses_where_one_is_or_no_share_is_mounted(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("sys.argv", ["serve", "--create-ledger"])
    (tmp_path / "deadpan-spend.json").write_text('{"kept": true}', encoding="utf-8")
    monkeypatch.setenv("DEADPAN_DATA_DIR", str(tmp_path))
    with pytest.raises(SystemExit, match="already a spend ledger"):
        serve()
    assert (tmp_path / "deadpan-spend.json").read_text() == '{"kept": true}'
    # A folder made here would look like a mounted share to the next start.
    monkeypatch.setenv("DEADPAN_DATA_DIR", str(tmp_path / "data"))
    with pytest.raises(SystemExit, match="not a folder"):
        serve()
    assert not (tmp_path / "data").exists()


def test_the_server_is_wired_from_its_settings(tmp_path, monkeypatch):
    # The server finds the map and the recorded games from where it starts,
    # the repository root, whose transcripts/ can hold more than the pilot:
    # here, the pilot's 11 games and a batch of scripted ones.
    root = tmp_path / "root"
    (root / "transcripts").mkdir(parents=True)
    (root / "data").symlink_to(REPO / "data")
    shutil.copytree(REPO / "transcripts" / "pilot", root / "transcripts" / "pilot")
    a_scripted_transcript(root / "transcripts" / "batch")
    monkeypatch.chdir(root)
    share = tmp_path / "share"
    share.mkdir()
    scripted = ServerParts.from_settings(
        ServerSettings(players="scripted", data_dir=share)
    )
    assert scripted.persistent is True
    assert scripted.blocked() is None
    assert scripted.recorded_games() == 11
    llm = ServerParts.from_settings(ServerSettings(data_dir=share))
    assert "Azure settings" in llm.blocked()


def test_the_lifespan_stops_the_broadcast_without_holding_up_the_event_loop(
    tmp_path, caplog
):
    # The game thread goes on only after the open stream has ended, which takes
    # the event loop. A stop() that held the loop would wait out its 5 s for
    # the game thread and warn that a call might go unbooked.
    game = Paused()
    app = create_app(parts_for(tmp_path, game=game))
    with (
        caplog.at_level(logging.WARNING, logger="deadpan.server.broadcast"),
        TestClient(app) as client,
    ):
        watching, sent = open_live(client, app)
        assert game.half_time.wait(10)

        async def release_once_the_stream_ends():
            await asyncio.wrap_future(watching)
            game.go_on.set()

        client.portal.start_task_soon(release_once_the_stream_ends)
    assert game.go_on.is_set()
    assert "still running" not in caplog.text
    assert sent[-1] == {"type": "http.response.body", "body": b"", "more_body": False}


def test_a_stream_open_when_the_server_stops_is_finished_not_dropped(
    tmp_path, monkeypatch
):
    game = Paused()
    app = create_app(parts_for(tmp_path, game=game))
    with TestClient(app) as client:
        watching, sent = open_live(client, app)
        assert game.half_time.wait(10)
        # What sse-starlette's wrapper on uvicorn's signal handler does when
        # Ctrl-C or SIGTERM reaches the server.
        monkeypatch.setattr(AppStatus, "should_exit", True)
        watching.result(timeout=10)
        game.go_on.set()
    # Without this last message uvicorn logs "ASGI callable returned without
    # completing response" and drops the connection.
    assert sent[-1] == {"type": "http.response.body", "body": b"", "more_body": False}
    assert [kind for kind, _ in events_in(body_of(sent))] == ["game", "tick"]


def test_a_finished_stream_gives_its_slot_back(tmp_path):
    parts = parts_for(tmp_path)
    with TestClient(create_app(parts)) as client:
        client.get("/live")
    assert [parts.limits.open("testclient") for _ in range(3)] == [None, None, None]
