import asyncio
import contextlib
import json
import logging
import random
import threading
import time
from types import SimpleNamespace

import pytest
from helpers import ISLAND, Calendar
from programmes import LiveStub, Paused, Stub, scripted_game
from stand_in import FakeAzure, plays_safe

from deadpan.llm.adapter import AzureProvider, CallsStopped, Message, Settings
from deadpan.llm.budget import SpendLedger
from deadpan.server.app import count_streaming
from deadpan.server.broadcast import (
    CHOICE_FAILED,
    NO_WAIT,
    NOBODY_WATCHING,
    SERVER_ERROR,
    UNWATCHED_LIVE_SECONDS,
    WATCH_BEFORE_LIVE_SECONDS,
    Broadcast,
    Pacing,
)
from deadpan.server.games import (
    COOL_DOWN_SECONDS,
    GameStopped,
    Programme,
    ReplayPool,
)
from deadpan.server.guards import CoolDown, DailyBook


async def watch(broadcast, last_id=None, until=None, events=None):
    """The events a viewer is sent. Given `events`, they are kept there as
    they come, so a viewer that is cancelled still leaves what it saw."""
    events = [] if events is None else events
    async with contextlib.aclosing(broadcast.subscribe(last_id)) as stream:
        async for event in stream:
            events.append(event)
            if until is not None and until(events):
                break
    return events


async def leave(visit):
    """Closes a viewer's stream, as the page does when its tab is hidden or shut."""
    visit.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await visit


def run(broadcast, scenario):
    async def main():
        broadcast.start(asyncio.get_running_loop())
        try:
            return await asyncio.wait_for(scenario(), timeout=30)
        finally:
            broadcast.stop()

    return asyncio.run(main())


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def at_once(monkeypatch):
    # For tests about a live game already under way, not about how it starts.
    monkeypatch.setattr("deadpan.server.broadcast.WATCH_BEFORE_LIVE_SECONDS", 0)


def test_a_viewer_gets_one_whole_game_in_order():
    broadcast = Broadcast(Stub(scripted_game), NO_WAIT, stop_after=1)
    events = run(broadcast, lambda: watch(broadcast))
    kinds = [e.type for e in events]
    assert kinds[0] == "game"
    assert kinds[-1] == "end"
    assert {"tick", "meeting", "thinking", "statement", "voted", "result"} <= set(kinds)
    ids = [e.id for e in events]
    assert ids == sorted(set(ids))
    assert {e.data["game_id"] for e in events} == {events[0].id}


def test_no_game_starts_until_someone_watches():
    stub = Stub(scripted_game)
    broadcast = Broadcast(stub, NO_WAIT, stop_after=1)

    async def scenario():
        await asyncio.sleep(0.2)
        asked_while_nobody_watched = stub.asked
        events = await watch(broadcast)
        return asked_while_nobody_watched, events[0].type

    assert run(broadcast, scenario) == (0, "game")


def test_a_late_viewer_catches_up_and_then_sees_what_everyone_sees():
    game = Paused()
    broadcast = Broadcast(Stub(game), NO_WAIT, stop_after=1)

    async def scenario():
        first = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(game.half_time.wait, 10)
        late = asyncio.create_task(watch(broadcast))
        await asyncio.sleep(0.05)
        game.go_on.set()
        return await first, await late

    first, late = run(broadcast, scenario)
    assert late == first
    assert [e.type for e in first][:2] == ["game", "tick"]


def test_a_reconnect_resumes_after_the_last_event_it_saw():
    game = Paused()
    broadcast = Broadcast(Stub(game), NO_WAIT, stop_after=1)

    async def scenario():
        first = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(game.half_time.wait, 10)
        seen = await watch(broadcast, until=lambda events: len(events) == 2)
        resumed = asyncio.create_task(watch(broadcast, last_id=seen[-1].id))
        await asyncio.sleep(0.05)
        game.go_on.set()
        return await first, seen, await resumed

    first, seen, resumed = run(broadcast, scenario)
    assert seen == first[:2]
    assert resumed == first[2:]


def test_an_ingress_cut_mid_live_game_does_not_stop_it(at_once):
    clock = Clock()
    game = Paused()
    stub = LiveStub(game)
    broadcast = Broadcast(stub, NO_WAIT, stop_after=1, clock=clock)

    async def scenario():
        seen = await watch(broadcast, until=lambda events: events[-1].type == "tick")
        # The browser is back a second after the cut.
        clock.now += 1
        back = asyncio.create_task(watch(broadcast, last_id=seen[-1].id))
        await asyncio.sleep(0)
        game.go_on.set()
        return await back

    back = run(broadcast, scenario)
    assert [e.data["text"] for e in back if e.type == "notice"] == []
    assert back[-1].type == "end"
    assert back[-1].data["reason"] != "stopped"
    assert stub.asked == 1


@pytest.mark.parametrize("last_id", [1, 10**15])
def test_an_id_from_another_game_or_server_gets_the_game_from_its_start(last_id):
    game = Paused()
    broadcast = Broadcast(Stub(game), NO_WAIT, stop_after=1)

    async def scenario():
        first = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(game.half_time.wait, 10)
        stale = asyncio.create_task(watch(broadcast, last_id=last_id))
        await asyncio.sleep(0.05)
        game.go_on.set()
        return await first, await stale

    first, stale = run(broadcast, scenario)
    assert stale == first


def test_failed_games_end_as_stopped_and_the_broadcast_goes_on():
    def stops(observer):
        raise GameStopped("The live game stopped early: a call to Azure failed.")

    def breaks(observer):
        raise KeyError("a bug in a game")

    stub = Stub(stops, breaks, OSError("the share is not answering"), scripted_game)
    broadcast = Broadcast(stub, NO_WAIT, stop_after=3)
    events = run(broadcast, lambda: watch(broadcast))
    notices = [e.data["text"] for e in events if e.type == "notice"]
    assert notices == [
        "The live game stopped early: a call to Azure failed.",
        SERVER_ERROR,
        CHOICE_FAILED,
    ]
    reasons = [e.data["reason"] for e in events if e.type == "end"]
    assert reasons[:2] == ["stopped", "stopped"]
    assert reasons[2] != "stopped"
    assert stub.asked == 4


def test_a_viewer_who_joins_in_the_interval_is_told_the_seconds_left():
    clock = Clock()
    pacing = Pacing(tick=0, reveal=0, think=0, intermission=20)
    broadcast = Broadcast(
        Stub(scripted_game, scripted_game), pacing, stop_after=2, clock=clock
    )

    def at_the_interval(events):
        return events[-1].type == "intermission"

    async def scenario():
        first = await watch(broadcast, until=at_the_interval)
        clock.now += 15
        late = await watch(broadcast, until=at_the_interval)
        return (
            first[-1].data["seconds"],
            [e.type for e in late],
            late[-1].data["seconds"],
        )

    # Only the countdown: the finished game's `end` would make the page stop.
    assert run(broadcast, scenario) == (20, ["intermission"], 5)


def test_a_reconnect_that_missed_end_in_an_empty_room_gets_end_not_a_new_game():
    # With the only viewer gone for the second of the reconnect, the game ends
    # to an empty room. The browser comes back with the id it last saw.
    game = Paused()
    stub = Stub(game, scripted_game)
    pacing = Pacing(tick=0, reveal=0, think=0, intermission=5)
    broadcast = Broadcast(stub, pacing, stop_after=2)

    async def scenario():
        seen = await watch(broadcast, until=lambda events: len(events) == 2)
        game.go_on.set()
        for _ in range(500):
            if broadcast.showing == "idle":
                break
            await asyncio.sleep(0.01)
        resumed = await watch(broadcast, last_id=seen[-1].id)
        await asyncio.sleep(0.05)
        return seen, resumed, stub.asked

    seen, resumed, asked = run(broadcast, scenario)
    assert resumed[-1].type == "end"
    assert {e.data["game_id"] for e in resumed} == {seen[0].id}
    assert asked == 1


def test_a_reconnect_that_missed_end_while_others_watch_gets_end_not_the_countdown():
    game = Paused()
    pacing = Pacing(tick=0, reveal=0, think=0, intermission=5)
    broadcast = Broadcast(Stub(game, scripted_game), pacing, stop_after=2)

    async def scenario():
        stays = asyncio.create_task(watch(broadcast))
        seen = await watch(broadcast, until=lambda events: len(events) == 2)
        game.go_on.set()
        for _ in range(500):
            if broadcast.showing == "intermission":
                break
            await asyncio.sleep(0.01)
        resumed = await watch(broadcast, last_id=seen[-1].id)
        await leave(stays)
        return seen, resumed

    seen, resumed = run(broadcast, scenario)
    assert [e.type for e in resumed][-1] == "end"
    assert {e.data["game_id"] for e in resumed} == {seen[0].id}


class OutlookHeld(Stub):
    """Holds the interval at its start, in outlook(), until `release` is set."""

    def __init__(self, *plays):
        super().__init__(*plays)
        self.interval_begins = threading.Event()
        self.release = threading.Event()

    def outlook(self):
        self.interval_begins.set()
        if not self.release.wait(10):
            raise TimeoutError("nothing let the interval begin")
        return super().outlook()


def test_after_an_interval_nobody_watched_the_next_viewer_gets_a_new_game():
    # The viewer leaves while the interval is held at its start, so nobody is
    # there when it ends, however slowly the event loop handles the leaving.
    pacing = Pacing(tick=0, reveal=0, think=0, intermission=0.05)
    stub = OutlookHeld(scripted_game, scripted_game)
    broadcast = Broadcast(stub, pacing, stop_after=2)

    async def scenario():
        seen = []
        visit = asyncio.create_task(watch(broadcast, events=seen))
        assert await asyncio.to_thread(stub.interval_begins.wait, 10)
        await leave(visit)
        stub.release.set()
        for _ in range(500):
            if broadcast.showing == "idle":
                break
            await asyncio.sleep(0.01)
        showing = broadcast.showing
        second = await watch(broadcast)
        return seen[0].data["game_id"], showing, second

    first_game, showing, second = run(broadcast, scenario)
    assert showing == "idle"
    assert second[0].type == "game"
    assert second[0].data["game_id"] != first_game


def test_a_reconnect_during_the_interval_gets_the_next_game_not_a_repeat():
    pacing = Pacing(tick=0, reveal=0, think=0, intermission=0.5)
    broadcast = Broadcast(Stub(scripted_game, scripted_game), pacing, stop_after=2)

    async def scenario():
        first = await watch(broadcast, until=lambda e: e[-1].type == "intermission")
        back = await watch(broadcast, last_id=first[-1].id)
        return first, back

    first, back = run(broadcast, scenario)
    assert back[0].type == "game"
    assert back[0].data["game_id"] != first[0].data["game_id"]
    assert back[-1].type == "end"


class OutlookFails(Stub):
    def outlook(self):
        raise OSError("the share is not answering")


def test_a_failing_outlook_still_gives_an_interval_and_the_next_game():
    broadcast = Broadcast(
        OutlookFails(scripted_game, scripted_game), NO_WAIT, stop_after=2
    )
    events = run(broadcast, lambda: watch(broadcast))
    assert [e.type for e in events].count("end") == 2
    [interval] = [e.data for e in events if e.type == "intermission"]
    assert interval["next_mode"] == "replay"


def test_alive_only_while_the_game_thread_runs():
    broadcast = Broadcast(Stub(), NO_WAIT)

    async def scenario():
        return broadcast.alive

    assert broadcast.alive is False
    assert run(broadcast, scenario) is True
    assert broadcast.alive is False


def test_closing_for_the_day_lets_the_game_finish_then_closes_every_stream():
    game = Paused()
    stub = Stub(game, scripted_game)
    broadcast = Broadcast(stub, NO_WAIT)

    async def scenario():
        watching = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(game.half_time.wait, 10)
        broadcast.close_for_today("Live viewing is closed for today.")
        game.go_on.set()
        return await watching

    events = run(broadcast, scenario)
    assert [e.type for e in events][-2:] == ["end", "closed"]
    assert events[-1].data["text"] == "Live viewing is closed for today."
    assert stub.asked == 1
    assert broadcast.closed


def test_a_new_day_reopens_the_real_broadcast(tmp_path):
    calendar = Calendar()
    book = DailyBook(
        tmp_path / "today.json", games_per_day=10, streaming_hours=1.0, today=calendar
    )
    game = Paused()
    broadcast = Broadcast(Stub(game, scripted_game), NO_WAIT, stop_after=2)

    async def scenario():
        watching = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(game.half_time.wait, 10)
        count_streaming(book, broadcast, 3600)
        game.go_on.set()
        first = await watching
        calendar.day = "2026-11-23"
        count_streaming(book, broadcast, 15)
        return first, await watch(broadcast)

    first, second = run(broadcast, scenario)
    assert [e.type for e in first][-2:] == ["end", "closed"]
    assert (second[0].type, second[-1].type) == ("game", "end")
    assert second[0].data["game_id"] != first[0].data["game_id"]


def test_a_real_programme_plays_through_the_flow_in_the_game_thread(tmp_path):
    # The production path: DeadpanFlow's kickoff inside the worker thread while
    # the asyncio loop runs in the main one.
    programme = Programme(
        players="scripted",
        live_enabled=True,
        board=ISLAND,
        book=DailyBook(tmp_path / "today.json", games_per_day=10, streaming_hours=3),
        pool=ReplayPool([], ISLAND, random.Random(1)),
        provider=None,
        ledger=SpendLedger(path=tmp_path / "spend.json"),
        persistent=False,
        transcripts=tmp_path / "transcripts",
        rng=random.Random(1),
        cool_down=CoolDown(tmp_path / "cool-down.json", COOL_DOWN_SECONDS),
    )
    broadcast = Broadcast(programme, NO_WAIT, stop_after=1)
    events = run(broadcast, lambda: watch(broadcast))
    assert events[0].data["played_by"] == "scripted"
    assert events[-1].type == "end"
    assert events[-1].data["winner"] is not None


def test_a_stop_part_way_through_a_flow_game_is_not_logged_as_an_error(
    tmp_path, caplog
):
    # Through DeadpanFlow, as the server plays, so CrewAI runs the listener
    # the stop ends. Each tick waits, so the stop lands part way.
    programme = Programme(
        players="scripted",
        live_enabled=True,
        board=ISLAND,
        book=DailyBook(tmp_path / "today.json", games_per_day=10, streaming_hours=3),
        pool=ReplayPool([], ISLAND, random.Random(1)),
        provider=None,
        ledger=SpendLedger(path=tmp_path / "spend.json"),
        persistent=False,
        transcripts=tmp_path / "transcripts",
        rng=random.Random(1),
        cool_down=CoolDown(tmp_path / "cool-down.json", COOL_DOWN_SECONDS),
    )
    broadcast = Broadcast(programme, Pacing(tick=0.05, reveal=0, think=0))

    async def scenario():
        seen = await watch(broadcast, until=lambda events: events[-1].type == "tick")
        await asyncio.to_thread(broadcast.stop)
        return seen

    with caplog.at_level(logging.WARNING):
        run(broadcast, scenario)
    assert not broadcast.alive
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


def test_a_listener_that_fails_is_still_logged_as_an_error(caplog):
    with caplog.at_level(logging.ERROR, logger="crewai.flow.runtime"):
        logging.getLogger("crewai.flow.runtime").error(
            "Error executing listener hold_meeting: the share is not answering"
        )
    assert "the share is not answering" in caplog.text


def test_a_viewer_who_leaves_at_end_is_never_shown_that_game_again():
    # The page closes its stream on `end`; the next press must not get the
    # finished game back, which would make the page stop at once.
    pacing = Pacing(tick=0, reveal=0, think=0, intermission=0.2)
    broadcast = Broadcast(Stub(scripted_game, scripted_game), pacing, stop_after=2)

    async def scenario():
        first = await watch(broadcast, until=lambda e: e[-1].type == "end")
        second = await watch(broadcast)
        return first[0].data["game_id"], second

    finished, second = run(broadcast, scenario)
    stale = [e for e in second if e.data["game_id"] == finished]
    assert [e.type for e in stale] in ([], ["intermission"])
    assert second[-1].type == "end"
    assert second[-1].data["game_id"] != finished


class HeldReply:
    """Replies as plays_safe does, but holds the first call until `release` is set."""

    def __init__(self):
        self.calls = 0
        self.in_flight = threading.Event()
        self.release = threading.Event()

    def __call__(self, messages):
        self.calls += 1
        if self.calls == 1:
            self.in_flight.set()
            if not self.release.wait(10):
                raise TimeoutError("nothing released the held reply")
        return plays_safe(messages)


class Billing(FakeAzure):
    """Books each reply in the ledger once it is back, and sends nothing once
    told to stop, as AzureProvider does."""

    stopped = False

    def stop_calls(self):
        self.stopped = True

    def complete(self, messages, **kwargs):
        if self.stopped:
            raise CallsStopped("the program is stopping")
        reply = super().complete(messages, **kwargs)
        self.ledger.record(reply.prompt_tokens, reply.completion_tokens)
        return reply


def live_programme(tmp_path, answer, provider=None):
    ledger = provider.ledger if provider else priced_ledger(tmp_path / "spend.json")
    return Programme(
        players="agents",
        live_enabled=True,
        board=ISLAND,
        book=DailyBook(tmp_path / "today.json", games_per_day=10, streaming_hours=3),
        pool=ReplayPool([], ISLAND, random.Random(1)),
        provider=provider or Billing(answer, ledger),
        ledger=ledger,
        persistent=True,
        transcripts=tmp_path / "transcripts",
        rng=random.Random(1),
        cool_down=CoolDown(tmp_path / "cool-down.json", COOL_DOWN_SECONDS),
    )


def priced_ledger(path):
    return SpendLedger(path=path, price_input_per_m=0.25, price_output_per_m=2.0)


def azure_answering(tmp_path, replies):
    """A real AzureProvider whose SDK client answers each request with the
    next of `replies`, each a function that returns the reply's text."""
    settings = Settings(endpoint="https://example.invalid/openai/v1/", api_key="test")
    provider = AzureProvider(settings, priced_ledger(tmp_path / "spend.json"))
    sent = []

    def create(**payload):
        sent.append(payload)
        text = replies[min(len(sent), len(replies)) - 1](payload)
        return SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20),
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=text), finish_reason="stop"
                )
            ],
        )

    completions = SimpleNamespace(create=create)
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return provider, sent


def test_a_re_ask_after_stop_sends_no_second_call(tmp_path, monkeypatch, at_once):
    # The first reply comes back after stop() as one the referee rejects, and
    # the game asks again at once, with no observer hook in between to end it.
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "2")
    in_flight, release = threading.Event(), threading.Event()

    def held_then_rejected(payload):
        in_flight.set()
        if not release.wait(10):
            raise TimeoutError("nothing released the held call")
        return "this is not json"

    def plays_safe_too(payload):
        return plays_safe([Message("user", payload["messages"][-1]["content"])])

    provider, sent = azure_answering(tmp_path, [held_then_rejected, plays_safe_too])
    programme = live_programme(tmp_path, None, provider)
    broadcast = Broadcast(programme, NO_WAIT)

    async def scenario():
        watching = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(in_flight.wait, 10)
        threading.Timer(0.1, release.set).start()
        await asyncio.to_thread(broadcast.stop)
        await watching

    run(broadcast, scenario)
    assert len(sent) == 1
    assert programme.ledger.project_total().calls == 1
    assert not programme.cool_down.active()


def test_a_live_game_stopped_mid_call_books_that_call_and_makes_no_other(
    tmp_path, monkeypatch, at_once
):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "2")
    held = HeldReply()
    programme = live_programme(tmp_path, held)
    broadcast = Broadcast(programme, NO_WAIT)

    async def scenario():
        watching = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(held.in_flight.wait, 10)
        threading.Timer(0.1, held.release.set).start()
        broadcast.stop()
        ended = not broadcast.alive
        await watching
        return ended

    assert run(broadcast, scenario) is True
    assert held.calls == 1
    assert programme.ledger.project_total().calls == 1


def test_stop_waits_out_the_llm_timeout_then_warns_a_call_may_go_unbooked(
    tmp_path, monkeypatch, caplog, at_once
):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "0.3")
    monkeypatch.setattr("deadpan.server.broadcast.WIND_DOWN_SECONDS", 0)
    held = HeldReply()
    broadcast = Broadcast(live_programme(tmp_path, held), NO_WAIT)

    async def scenario():
        watching = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(held.in_flight.wait, 10)
        started = time.monotonic()
        broadcast.stop()
        waited, left_running = time.monotonic() - started, broadcast.alive
        held.release.set()
        while broadcast.alive:
            await asyncio.sleep(0.02)
        await watching
        return waited, left_running

    with caplog.at_level(logging.WARNING, logger="deadpan.server.broadcast"):
        waited, left_running = run(broadcast, scenario)
    assert waited >= 0.25
    assert left_running
    assert "never written to the spend ledger" in caplog.text
    # Even a reply that comes back after stop() gave up leads to no further call.
    assert held.calls == 1


def looking_ahead(programme, monkeypatch):
    """An event the broadcast sets when it asks whether the next game is live,
    which it does just before the watch wait."""
    looked = threading.Event()
    asks = programme.next_calls_llm

    def next_calls_llm():
        looked.set()
        return asks()

    monkeypatch.setattr(programme, "next_calls_llm", next_calls_llm)
    return looked


def test_a_visit_shorter_than_the_wait_takes_no_live_game(tmp_path, monkeypatch):
    programme = live_programme(tmp_path, plays_safe)
    looked = looking_ahead(programme, monkeypatch)
    broadcast = Broadcast(programme, NO_WAIT, clock=Clock())

    async def scenario():
        visit = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(looked.wait, 10)
        await leave(visit)

    run(broadcast, scenario)
    assert programme.book.games_left() == 10
    assert programme.ledger.project_total().calls == 0


def test_a_live_game_starts_once_its_first_viewer_has_stayed_for_the_wait(
    tmp_path, monkeypatch
):
    clock = Clock()
    programme = live_programme(tmp_path, plays_safe)
    looked = looking_ahead(programme, monkeypatch)
    broadcast = Broadcast(programme, NO_WAIT, stop_after=1, clock=clock)

    async def scenario():
        first = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(looked.wait, 10)
        left_while_waiting = programme.book.games_left()
        clock.now += WATCH_BEFORE_LIVE_SECONDS
        # In the server the game thread wakes by itself when the wait is up.
        # This clock does not move in real time, so a second viewer wakes it.
        second = await watch(broadcast)
        return left_while_waiting, await first, second

    left_while_waiting, first, second = run(broadcast, scenario)
    assert left_while_waiting == 10
    assert (first[0].type, first[0].data["mode"]) == ("game", "live")
    assert second == first
    assert programme.book.games_left() == 9


async def look_in(broadcast):
    """A visit of a moment, which wakes the game thread to read the clock again."""
    visit = asyncio.create_task(watch(broadcast))
    # One turn of the loop runs the visit up to its first wait, subscribed.
    await asyncio.sleep(0)
    await leave(visit)


def test_a_viewer_who_drops_inside_the_watch_wait_starts_it_again():
    # Cut off 5 s into the wait and back 1 s later, the browser waits the full
    # WATCH_BEFORE_LIVE_SECONDS again: a cut costs at most that much.
    clock = Clock()
    stub = LiveStub(scripted_game)
    broadcast = Broadcast(stub, NO_WAIT, stop_after=1, clock=clock)

    async def scenario():
        arrived = clock.now
        visit = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(stub.looked_ahead.wait, 10)
        clock.now = arrived + 5
        await leave(visit)
        clock.now = returned = arrived + 6
        back = asyncio.create_task(watch(broadcast))
        await asyncio.sleep(0)
        clock.now = arrived + WATCH_BEFORE_LIVE_SECONDS
        await look_in(broadcast)
        at_the_first_deadline = stub.asked
        clock.now = returned + WATCH_BEFORE_LIVE_SECONDS
        await look_in(broadcast)
        for _ in range(500):
            if stub.asked:
                break
            await asyncio.sleep(0.01)
        return at_the_first_deadline, stub.asked, await back

    at_the_first_deadline, after_the_return, played = run(broadcast, scenario)
    assert (at_the_first_deadline, after_the_return) == (0, 1)
    assert played[-1].type == "end"


@pytest.mark.parametrize(
    ("programme", "away", "stopped"),
    [
        (LiveStub, UNWATCHED_LIVE_SECONDS, True),
        (LiveStub, UNWATCHED_LIVE_SECONDS - 1, False),
        (Stub, 10 * UNWATCHED_LIVE_SECONDS, False),
    ],
)
def test_only_a_live_game_left_unwatched_past_the_grace_stops(
    programme, away, stopped, at_once
):
    clock = Clock()
    game = Paused()
    broadcast = Broadcast(programme(game), NO_WAIT, stop_after=1, clock=clock)

    async def scenario():
        seen = []
        visit = asyncio.create_task(watch(broadcast, events=seen))
        assert await asyncio.to_thread(game.half_time.wait, 10)
        await leave(visit)
        clock.now += away
        game.go_on.set()
        while broadcast.alive:
            await asyncio.sleep(0.02)
        # Back with the first id it saw, the viewer is sent the rest.
        return await watch(broadcast, last_id=seen[0].id)

    played = run(broadcast, scenario)
    notices = [e.data["text"] for e in played if e.type == "notice"]
    assert notices == ([NOBODY_WATCHING] if stopped else [])
    assert (played[-1].data["reason"] == "stopped") == stopped


def test_a_viewer_who_comes_back_starts_the_grace_again(at_once):
    clock = Clock()
    game = Paused()
    broadcast = Broadcast(LiveStub(game), NO_WAIT, stop_after=1, clock=clock)
    away = UNWATCHED_LIVE_SECONDS - 1

    async def scenario():
        seen = []
        visit = asyncio.create_task(watch(broadcast, events=seen))
        assert await asyncio.to_thread(game.half_time.wait, 10)
        await leave(visit)
        clock.now += away
        # Back for long enough to catch up, then gone again.
        await watch(broadcast, until=lambda events: events[-1].type == "tick")
        clock.now += away
        game.go_on.set()
        while broadcast.alive:
            await asyncio.sleep(0.02)
        return await watch(broadcast, last_id=seen[0].id)

    assert run(broadcast, scenario)[-1].data["reason"] != "stopped"


def test_an_unwatched_live_game_keeps_what_it_paid_for_and_asks_no_more(
    tmp_path, monkeypatch, at_once
):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "2")
    clock = Clock()
    held = HeldReply()
    programme = live_programme(tmp_path, held)
    broadcast = Broadcast(programme, NO_WAIT, clock=clock)

    async def scenario():
        visit = asyncio.create_task(watch(broadcast))
        assert await asyncio.to_thread(held.in_flight.wait, 10)
        await leave(visit)
        clock.now += UNWATCHED_LIVE_SECONDS
        held.release.set()
        while broadcast.showing != "idle":
            await asyncio.sleep(0.02)

    run(broadcast, scenario)
    [saved] = (tmp_path / "transcripts").glob("*.json")
    record = json.loads(saved.read_text(encoding="utf-8"))
    assert (record["finished"], record["spend"]["calls"]) == (False, 1)
    assert held.calls == 1
    assert programme.ledger.project_total().calls == 1
