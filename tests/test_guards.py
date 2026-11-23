import logging
import threading

import pytest
from helpers import Calendar

from deadpan.server import guards
from deadpan.server.guards import (
    CoolDown,
    DailyBook,
    StreamLimits,
    client_address,
)


def book_at(path, calendar, games=2, hours=1.0):
    return DailyBook(path, games_per_day=games, streaming_hours=hours, today=calendar)


def test_a_new_utc_day_gives_back_the_games_and_the_hours(tmp_path):
    calendar = Calendar()
    book = book_at(tmp_path / "today.json", calendar)
    assert [book.take_game() for _ in range(3)] == [True, True, False]
    book.add_streaming(3600)
    assert (book.games_left(), book.streaming_left()) == (0, 0)
    calendar.day = "2026-11-23"
    assert (book.games_left(), book.streaming_left()) == (2, 3600)


def test_the_book_survives_a_restart(tmp_path):
    calendar = Calendar()
    book_at(tmp_path / "today.json", calendar).take_game()
    assert book_at(tmp_path / "today.json", calendar).games_left() == 1


def test_two_replicas_on_one_book_lose_nothing_either_counted(tmp_path):
    # During a rollout the old replica and the new one share the book.
    calendar = Calendar()
    old = DailyBook(tmp_path / "today.json", 10, 3.0, today=calendar)
    new = DailyBook(tmp_path / "today.json", 10, 3.0, today=calendar)
    old.take_game()
    old.take_game()
    new.take_game()
    old.add_streaming(60)
    new.add_streaming(30)
    after = DailyBook(tmp_path / "today.json", 10, 3.0, today=calendar)
    assert (after.games_left(), after.streaming_left()) == (7, 3 * 3600 - 90)


def test_a_count_whose_write_failed_goes_in_with_the_next_one(tmp_path, monkeypatch):
    calendar = Calendar()
    book = DailyBook(tmp_path / "today.json", 10, 3.0, today=calendar)
    written = guards.write_json

    def refuse(path, value):
        raise OSError("the share is not answering")

    monkeypatch.setattr(guards, "write_json", refuse)
    book.take_game()
    monkeypatch.setattr(guards, "write_json", written)
    book.take_game()
    after = DailyBook(tmp_path / "today.json", 10, 3.0, today=calendar)
    assert after.games_left() == 8


def test_a_lower_count_on_file_does_not_lower_this_replicas(tmp_path):
    # A replica that writes its own counts whole, as one without this change
    # does, can leave the file lower than what this replica has seen.
    calendar = Calendar()
    book = DailyBook(tmp_path / "today.json", 10, 3.0, today=calendar)
    book.take_game()
    guards.write_json(
        tmp_path / "today.json",
        {"day": calendar.day, "live_games": 0, "streaming_seconds": 0.0},
    )
    book.take_game()
    assert book.games_left() == 8
    assert DailyBook(tmp_path / "today.json", 10, 3.0, today=calendar).games_left() == 8


def test_an_unreadable_book_counts_today_as_used_up(tmp_path):
    calendar = Calendar()
    (tmp_path / "today.json").write_text("{", encoding="utf-8")
    book = book_at(tmp_path / "today.json", calendar)
    assert (book.games_left(), book.streaming_left()) == (0, 0)
    calendar.day = "2026-11-23"
    assert (book.games_left(), book.streaming_left()) == (2, 3600)


def test_a_failed_write_keeps_the_count_and_logs_it(tmp_path, monkeypatch, caplog):
    book = book_at(tmp_path / "today.json", Calendar())

    def refuse(path, value):
        raise OSError("the share is not answering")

    monkeypatch.setattr(guards, "write_json", refuse)
    with caplog.at_level(logging.WARNING):
        assert book.take_game() is True
    assert book.games_left() == 1
    assert "the share is not answering" in caplog.text


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def test_a_cool_down_outlasts_a_restart_and_ends_on_time(tmp_path):
    clock = Clock()
    path = tmp_path / "cool-down.json"
    CoolDown(path, 900, clock).start()
    clock.now += 899
    assert CoolDown(path, 900, clock).active()
    clock.now += 1
    assert not CoolDown(path, 900, clock).active()
    assert not CoolDown(tmp_path / "never-written.json", 900, clock).active()


def test_an_unreadable_cool_down_counts_as_one_begun_at_start(tmp_path, caplog):
    clock = Clock()
    path = tmp_path / "cool-down.json"
    path.write_text("{", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        cool_down = CoolDown(path, 900, clock)
    assert cool_down.active()
    assert str(path) in caplog.text
    clock.now += 900
    assert not cool_down.active()


def test_a_cool_down_that_cannot_be_saved_still_holds_in_memory(
    tmp_path, monkeypatch, caplog
):
    def refuse(path, value):
        raise OSError("the share is not answering")

    monkeypatch.setattr(guards, "write_json", refuse)
    cool_down = CoolDown(tmp_path / "cool-down.json", 900, Clock())
    with caplog.at_level(logging.WARNING):
        cool_down.start()
    assert cool_down.active()
    assert "the share is not answering" in caplog.text


def test_three_streams_per_address_and_a_limit_in_all():
    limits = StreamLimits(per_address=3, in_all=4)
    assert [limits.open("198.51.100.7") for _ in range(3)] == [None, None, None]
    assert "3 streams" in limits.open("198.51.100.7")
    limits.close("198.51.100.7")
    assert limits.open("198.51.100.7") is None
    assert limits.open("203.0.113.9") is None
    assert "full" in limits.open("192.0.2.1")


def test_an_address_that_has_streamed_its_minutes_is_refused_until_midnight():
    calendar = Calendar()
    limits = StreamLimits(minutes_per_address=30, today=calendar)
    limits.open("198.51.100.7")
    limits.add_watching(29 * 60)
    assert limits.used_up("198.51.100.7") is None
    # Seconds count only while the address has a stream open.
    limits.close("198.51.100.7")
    limits.add_watching(3600)
    assert limits.used_up("198.51.100.7") is None
    limits.open("198.51.100.7")
    limits.add_watching(60)
    refusal = limits.used_up("198.51.100.7")
    assert "30 minutes today" in refusal
    assert "midnight UTC" in refusal
    assert limits.used_up("203.0.113.9") is None
    calendar.day = "2026-11-23"
    assert limits.used_up("198.51.100.7") is None


def test_no_minutes_per_address_means_no_limit_per_address():
    limits = StreamLimits(minutes_per_address=0)
    limits.open("198.51.100.7")
    limits.add_watching(24 * 3600)
    assert limits.used_up("198.51.100.7") is None


@pytest.mark.parametrize(
    ("forwarded", "peer", "address"),
    [
        (["6.6.6.6, 203.0.113.9"], "10.0.0.4", "203.0.113.9"),
        (["6.6.6.6", "203.0.113.9"], "10.0.0.4", "203.0.113.9"),
        (["203.0.113.9"], "10.0.0.4", "203.0.113.9"),
        ([], "10.0.0.4", "10.0.0.4"),
        ([], None, "unknown"),
    ],
)
def test_the_address_is_the_rightmost_forwarded_entry(forwarded, peer, address):
    assert client_address(forwarded, peer) == address


@pytest.mark.parametrize(
    ("forwarded", "address"),
    [
        # The ingress appended the visitor, then the activator itself.
        (["198.51.100.7, 100.100.12.34"], "198.51.100.7"),
        (["6.6.6.6, 198.51.100.7, 100.100.1.42"], "198.51.100.7"),
        (["2001:db8::7", "100.100.1.42"], "2001:db8::7"),
        # Only one trailing entry is passed over, so a request whose own last
        # hops are inside Azure never reaches what its client wrote.
        (["203.0.113.9, 100.100.0.1, 100.100.0.2"], "100.100.0.1"),
        (["100.100.9.9, 198.51.100.7"], "198.51.100.7"),
        (["100.100.1.42"], "100.100.1.42"),
    ],
)
def test_the_activators_own_address_is_passed_over(forwarded, address):
    assert client_address(forwarded, "10.0.0.4") == address


def test_a_slow_write_to_the_share_does_not_hold_up_readers(tmp_path, monkeypatch):
    # The write lasts until the reader is done, so a reader that waited on it
    # would never finish while it is held.
    book = book_at(tmp_path / "today.json", Calendar())
    writing, done = threading.Event(), threading.Event()

    def held(path, value):
        writing.set()
        done.wait(10)

    monkeypatch.setattr(guards, "write_json", held)
    taker = threading.Thread(target=book.take_game)
    taker.start()
    assert writing.wait(10)
    read = []
    reader = threading.Thread(target=lambda: read.append(book.streaming_left()))
    reader.start()
    reader.join(10)
    still_writing = taker.is_alive()
    done.set()
    taker.join(10)
    assert (read, still_writing) == ([3600], True)
    assert book.games_left() == 1
