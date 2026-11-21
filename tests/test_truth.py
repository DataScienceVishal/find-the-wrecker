from pathlib import Path

import pytest
from helpers import make_state

from deadpan.game.state import Claim, Meeting, Sighting, Statement, Vote
from deadpan.game.truth import (
    check_claims,
    knowable_meetings,
    refuters_voting_for_the_wrecker,
    verdicts,
)
from deadpan.review import load_transcript, truth_text

FIRST_LIVE_GAME = (
    Path(__file__).parent.parent / "transcripts" / "pilot" / "seed-7-agents.json"
)

# Where everyone was at the end of tick 4. Bram is the wrecker, as in every
# state from helpers.make_state.
TICK_4 = [
    Sighting(tick=4, seat="Ada", room="Store", others=["Cleo"]),
    Sighting(tick=4, seat="Cleo", room="Store", others=["Ada"]),
    Sighting(tick=4, seat="Bram", room="Tower", others=["Dev"]),
    Sighting(tick=4, seat="Dev", room="Tower", others=["Bram"]),
    Sighting(tick=4, seat="Esme", room="Dock", others=[]),
    Sighting(tick=4, seat="Finn", room="Hall", others=[]),
]


def one_meeting(*statements, sightings=TICK_4, votes=()):
    meeting = Meeting(
        number=1,
        tick=5,
        called_by="Ada",
        cause="bell",
        statements=list(statements),
        votes=list(votes),
    )
    return make_state(sightings=list(sightings), meetings=[meeting])


def says(seat, room, saw=(), tick=4):
    return Statement(
        seat=seat, round=1, claims=[Claim(tick=tick, room=room, saw=list(saw))]
    )


def only_check(state):
    [check] = check_claims(state)
    return check


def test_a_true_claim():
    check = only_check(one_meeting(says("Ada", "Store", ["Cleo"])))
    assert check.verdict == "true"
    assert check.refuted_by == []


def test_a_false_place_is_disproved_by_whoever_was_really_there():
    check = only_check(one_meeting(says("Bram", "Store")))
    assert (check.verdict, check.real_room) == ("false place", "Tower")
    # Ada and Cleo were in the Store and did not see Bram; Dev saw him in the Tower.
    assert check.refuted_by == ["Ada", "Cleo", "Dev"]


def test_an_invented_sighting():
    check = only_check(one_meeting(says("Ada", "Store", ["Cleo", "Dev"])))
    assert (check.verdict, check.invented) == ("invented sighting", ["Dev"])


def test_naming_a_body_is_its_own_verdict():
    sightings = [Sighting(tick=4, seat="Ada", room="Yard", others=[], bodies=["Dev"])]
    check = only_check(one_meeting(says("Ada", "Yard", ["Dev"]), sightings=sightings))
    assert (check.verdict, check.bodies) == ("named a body", ["Dev"])


def test_an_omission_is_disproved_by_the_player_left_out():
    check = only_check(one_meeting(says("Ada", "Store")))
    assert (check.verdict, check.omitted) == ("omission", ["Cleo"])
    assert check.refuted_by == ["Cleo"]


def test_naming_someone_who_was_elsewhere_is_disproved_by_them():
    check = only_check(one_meeting(says("Bram", "Tower", ["Dev", "Esme"])))
    assert check.verdict == "invented sighting"
    # Esme was in the Dock, and Dev was in the Tower and saw no Esme there.
    assert check.refuted_by == ["Dev", "Esme"]


def test_a_keeper_elsewhere_who_saw_nothing_cannot_disprove_anything():
    check = only_check(one_meeting(says("Bram", "Tower", ["Dev"])))
    assert check.verdict == "true"
    assert "Finn" not in check.refuted_by


def test_only_a_disproved_wrecker_claim_makes_a_meeting_knowable():
    keeper_lies = one_meeting(says("Ada", "Tower"))
    assert knowable_meetings(check_claims(keeper_lies)) == []
    wrecker_lies = one_meeting(says("Bram", "Store"))
    assert knowable_meetings(check_claims(wrecker_lies)) == [1]


def test_counting_refuters_who_voted_for_the_wrecker():
    votes = [
        Vote(seat="Ada", choice="Bram"),
        Vote(seat="Cleo", choice="skip"),
        Vote(seat="Dev", choice="Esme"),
    ]
    state = one_meeting(says("Bram", "Store"), votes=votes)
    assert refuters_voting_for_the_wrecker(state, check_claims(state)) == (1, 3)


@pytest.mark.skipif(not FIRST_LIVE_GAME.exists(), reason="no first live game recorded")
def test_the_first_live_game():
    _, state = load_transcript(FIRST_LIVE_GAME)
    checks = check_claims(state)
    by_side = verdicts(checks)
    assert by_side["keepers"] == {"true": 10, "named a body": 1}
    assert by_side["wrecker"] == {"true": 3}
    assert knowable_meetings(checks) == []
    assert "Bram   tick 4   Yard         named a body (a body: Ada)" in truth_text(
        state
    )
