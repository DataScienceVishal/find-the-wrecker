import pytest

from deadpan.game.state import JobProgress, Seat, Sighting, Strike, TrailEntry


def test_a_seat_is_scripted_unless_told_otherwise():
    seat = Seat(name="Ada", role="keeper")
    assert seat.kind == "scripted"


def test_a_seat_rejects_an_unknown_role():
    with pytest.raises(ValueError):
        Seat(name="Ada", role="pirate")


def test_a_job_is_finished_once_done_reaches_needed():
    progress = JobProgress(job="lamp", room="Tower", needed=2)
    assert not progress.finished
    progress.done = 1
    assert not progress.finished
    progress.done = 2
    assert progress.finished


def test_a_trail_entry_rejects_an_unknown_action():
    with pytest.raises(ValueError):
        TrailEntry(tick=1, seat="Ada", action="dance", room="Hall")


def test_a_trail_entry_needs_no_target_for_waiting():
    entry = TrailEntry(tick=1, seat="Ada", action="wait", room="Hall")
    assert entry.target == ""


def test_two_strikes_never_share_one_witness_list():
    first = Strike(tick=3, by="Bram", target="Ada", room="Store")
    second = Strike(tick=7, by="Bram", target="Cleo", room="Dock")
    first.witnesses.append("Dev")
    assert second.witnesses == []


def test_a_sighting_starts_with_nobody_seen():
    sighting = Sighting(tick=2, seat="Ada", room="Hall")
    assert sighting.others == []
    assert sighting.bodies == []
