import pytest

from deadpan.game.state import (
    Claim,
    GameState,
    JobProgress,
    Meeting,
    Seat,
    Sighting,
    Statement,
    Strike,
    TrailEntry,
    Violation,
    Vote,
)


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


def test_a_statement_builds_its_claims_from_plain_dicts():
    statement = Statement(
        seat="Ada",
        round=1,
        claims=[{"tick": 7, "room": "Store", "saw": ["Bram"]}],
    )
    assert isinstance(statement.claims[0], Claim)
    assert statement.claims[0].saw == ["Bram"]


def test_a_statement_can_say_nothing():
    statement = Statement(seat="Ada", round=1)
    assert statement.claims == []
    assert statement.suspect is None
    assert statement.speech == ""


def test_a_bell_meeting_has_no_body():
    meeting = Meeting(number=1, tick=5, called_by="Ada", cause="bell")
    assert meeting.body is None
    assert meeting.ejected is None


def test_a_meeting_rejects_an_unknown_cause():
    with pytest.raises(ValueError):
        Meeting(number=1, tick=5, called_by="Ada", cause="boredom")


def test_a_meeting_builds_its_votes_from_plain_dicts():
    meeting = Meeting(
        number=1,
        tick=5,
        called_by="Ada",
        cause="bell",
        votes=[{"seat": "Ada", "choice": "skip"}],
    )
    assert isinstance(meeting.votes[0], Vote)
    assert meeting.votes[0].reason == ""


def test_a_violation_has_not_fallen_back_unless_told():
    violation = Violation(
        seat="Ada", phase="act", tick=3, raw="dance", reason="unknown action"
    )
    assert violation.fell_back is False


def test_a_game_state_builds_with_nothing_given():
    state = GameState()
    assert state.config.jobs_per_keeper == 3
    assert state.seats == []
    assert state.winner is None


def test_the_flow_owns_the_id_field():
    assert "id" not in GameState.model_fields


def test_a_filled_state_survives_a_trip_through_json():
    # Every field is filled so that each one is checked; the values do not
    # have to make a game that could really happen.
    state = GameState(
        seed=7,
        seats=[Seat(name="Ada", role="keeper"), Seat(name="Bram", role="wrecker")],
        wrecker="Bram",
        jobs={"Ada": [JobProgress(job="sweep", room="Hall", needed=1, done=1)]},
        cover=["count"],
        tick=4,
        positions={"Ada": "Hall", "Bram": "Store"},
        out={"Cleo": "taken"},
        bodies={"Dock": ["Cleo"]},
        ready_at=8,
        bells_rung=["Ada"],
        trail=[
            TrailEntry(tick=4, seat="Ada", action="work", room="Hall", target="sweep")
        ],
        strikes=[Strike(tick=4, by="Bram", target="Cleo", room="Dock")],
        sightings=[Sighting(tick=4, seat="Ada", room="Hall", others=["Dev"])],
        meetings=[
            Meeting(
                number=1,
                tick=2,
                called_by="Ada",
                cause="bell",
                statements=[
                    Statement(seat="Ada", round=1, claims=[Claim(tick=1, room="Hall")])
                ],
                votes=[Vote(seat="Ada", choice="skip")],
            )
        ],
        violations=[
            Violation(seat="Bram", phase="vote", tick=2, raw="{}", reason="no vote")
        ],
        pending=Meeting(
            number=2,
            tick=4,
            called_by="Ada",
            cause="body",
            body="Cleo",
            body_room="Dock",
        ),
        winner="keepers",
        reason="jobs",
    )
    assert GameState.model_validate_json(state.model_dump_json()) == state


def test_still_in_leaves_out_everyone_out_in_seat_order():
    state = GameState(
        seats=[
            Seat(name=name, role="keeper") for name in ["Ada", "Bram", "Cleo", "Dev"]
        ],
        out={"Bram": "taken", "Dev": "ejected"},
    )
    assert state.still_in() == ["Ada", "Cleo"]


def test_role_of_names_a_role_and_rejects_a_stranger():
    state = GameState(
        seats=[Seat(name="Ada", role="keeper"), Seat(name="Bram", role="wrecker")]
    )
    assert state.role_of("Bram") == "wrecker"
    with pytest.raises(ValueError):
        state.role_of("Zed")


def test_last_meeting_tick_is_zero_before_any_meeting():
    state = GameState()
    assert state.last_meeting_tick() == 0
    state.meetings.append(Meeting(number=1, tick=6, called_by="Ada", cause="bell"))
    assert state.last_meeting_tick() == 6


def test_unfinished_job_finds_the_first_job_left_in_a_room():
    state = GameState(
        jobs={
            "Ada": [
                JobProgress(job="wick", room="Lamp Room", needed=2, done=2),
                JobProgress(job="lens", room="Lamp Room", needed=1),
            ]
        }
    )
    assert state.unfinished_job("Ada", "Lamp Room").job == "lens"
    assert state.unfinished_job("Ada", "Jetty") is None
    assert state.unfinished_job("Bram", "Lamp Room") is None
