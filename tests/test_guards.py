import logging
import threading

import pytest
from helpers import Calendar

from deadpan.server import guards
from deadpan.server.guards import DailyBook, StreamLimits, client_address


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
