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
from deadpan.review import Tally, load_transcript, truth_text

PILOT = Path(__file__).parent.parent / "transcripts" / "pilot"
FIRST_LIVE_GAME = PILOT / "seed-7-agents.json"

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

# Bram, Cleo and Dev together in the Tower at tick 4. The tests that use this
# have Cleo taken before the meeting.
THREE_IN_THE_TOWER = [
    Sighting(tick=4, seat="Ada", room="Store", others=[]),
    Sighting(tick=4, seat="Bram", room="Tower", others=["Cleo", "Dev"]),
    Sighting(tick=4, seat="Cleo", room="Tower", others=["Bram", "Dev"]),
    Sighting(tick=4, seat="Dev", room="Tower", others=["Bram", "Cleo"]),
    Sighting(tick=4, seat="Esme", room="Dock", others=[]),
    Sighting(tick=4, seat="Finn", room="Hall", others=[]),
]


def one_meeting(*statements, sightings=TICK_4, votes=(), out=()):
    meeting = Meeting(
        number=1,
        tick=5,
        called_by="Ada",
        cause="bell",
        announced_out=list(out),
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


def test_a_wrecker_who_names_a_body_is_not_disproved_for_it():
    # Ada and Bram stood over Dev's body in the Store. Listing Dev under "saw"
    # is the misreading the speak prompt warns about, and Ada saw Dev too.
    sightings = [
        Sighting(tick=4, seat="Ada", room="Store", others=["Bram"], bodies=["Dev"]),
        Sighting(tick=4, seat="Bram", room="Store", others=["Ada"], bodies=["Dev"]),
    ]
    state = one_meeting(
        says("Bram", "Store", ["Ada", "Dev"]), sightings=sightings, out=["Dev"]
    )
    check = only_check(state)
    assert (check.verdict, check.refuted_by) == ("named a body", [])


# Ada at tick 4 with Cleo in the Store, where Esme's body lay. Every claim
# below but the first leaves Cleo out, though she is still in the game.
OVER_A_BODY = [
    Sighting(tick=4, seat="Ada", room="Store", others=["Cleo"], bodies=["Esme"])
]


@pytest.mark.parametrize(
    ("room", "saw", "verdict"),
    [
        ("Tower", ["Dev"], "false place"),
        ("Store", ["Dev", "Esme"], "invented sighting"),
        ("Store", ["Dev"], "invented sighting"),
        ("Store", ["Esme"], "named a body"),
        ("Store", [], "omission"),
    ],
)
def test_where_several_verdicts_apply_the_first_in_order_wins(room, saw, verdict):
    state = one_meeting(says("Ada", room, saw), sightings=OVER_A_BODY, out=["Esme"])
    assert only_check(state).verdict == verdict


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


def test_leaving_out_a_player_out_by_the_meeting_is_neither_omission_nor_disproof():
    # The speak prompt asks for players still in the game only, so Bram is
    # doing as told when he leaves out Cleo, and Dev cannot hold it against him.
    state = one_meeting(
        says("Bram", "Tower", ["Dev"]), sightings=THREE_IN_THE_TOWER, out=["Cleo"]
    )
    check = only_check(state)
    assert (check.verdict, check.omitted, check.refuted_by) == ("true", [], [])


def test_listing_a_player_out_by_the_meeting_who_was_there_stays_true():
    state = one_meeting(
        says("Bram", "Tower", ["Cleo", "Dev"]),
        sightings=THREE_IN_THE_TOWER,
        out=["Cleo"],
    )
    check = only_check(state)
    assert (check.verdict, check.refuted_by) == ("true", [])


def test_leaving_out_a_player_still_in_stays_an_omission_and_a_disproof():
    state = one_meeting(
        says("Bram", "Tower", ["Cleo"]), sightings=THREE_IN_THE_TOWER, out=["Cleo"]
    )
    check = only_check(state)
    assert (check.verdict, check.omitted, check.refuted_by) == (
        "omission",
        ["Dev"],
        ["Dev"],
    )


def pilot_claim(seed, meeting, seat, tick):
    """One checked claim from a pilot game, with every check in that game."""
    _, state = load_transcript(PILOT / f"seed-{seed}-agents.json")
    checks = check_claims(state)
    [check] = [
        c for c in checks if (c.meeting, c.seat, c.tick) == (meeting, seat, tick)
    ]
    return check, checks


@pytest.mark.parametrize(
    ("seed", "meeting", "seat", "tick"),
    [(1, 1, "Bram", 8), (3, 1, "Bram", 1), (5, 2, "Esme", 3)],
)
def test_a_pilot_wrecker_who_left_out_a_player_already_out_is_not_caught(
    seed, meeting, seat, tick
):
    # Bram left out Finn, Bram left out Ada, Esme left out Cleo: each one was
    # out by the meeting, and this was the only disproof in each meeting.
    check, checks = pilot_claim(seed, meeting, seat, tick)
    assert check.is_wrecker
    assert (check.verdict, check.omitted, check.refuted_by) == ("true", [], [])
    assert meeting not in knowable_meetings(checks)


def test_esme_leaving_out_finn_in_seed_10_is_still_caught():
    # Finn was still in the game, so this is the pilot's one real omission.
    check, checks = pilot_claim(10, 1, "Esme", 3)
    assert (check.verdict, check.omitted) == ("omission", ["Finn"])
    assert check.refuted_by == ["Bram", "Finn"]
    assert knowable_meetings(checks) == [1]


def test_the_pilot_totals():
    tally = Tally()
    for path in sorted(PILOT.glob("*.json")):
        _, state = load_transcript(path)
        tally.add(state, check_claims(state))
    assert tally.by_side["keepers"] == {"true": 125, "named a body": 1}
    assert tally.by_side["wrecker"] == {
        "true": 29,
        "false place": 3,
        "invented sighting": 2,
        "omission": 1,
    }
    assert (tally.knowable, tally.meetings) == (5, 13)
    assert (tally.voted, tally.holding) == (6, 9)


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


# Ticks 3 and 4 alike: Ada alone in the Store, Bram alone in the Tower, and
# nobody else placed to say where either of them was.
APART = [
    Sighting(tick=tick, seat=seat, room=room, others=others)
    for tick in (3, 4)
    for seat, room, others in [
        ("Ada", "Store", []),
        ("Bram", "Tower", []),
        ("Cleo", "Dock", []),
        ("Dev", "Hall", ["Esme", "Finn"]),
        ("Esme", "Hall", ["Dev", "Finn"]),
        ("Finn", "Hall", ["Dev", "Esme"]),
    ]
]


def test_a_keeper_who_disproves_two_wrecker_claims_holds_one_disproof():
    twice = Statement(
        seat="Bram",
        round=1,
        claims=[Claim(tick=3, room="Store"), Claim(tick=4, room="Store")],
    )
    state = one_meeting(twice, sightings=APART, votes=[Vote(seat="Ada", choice="Bram")])
    checks = check_claims(state)
    assert [c.refuted_by for c in checks] == [["Ada"], ["Ada"]]
    assert refuters_voting_for_the_wrecker(state, checks) == (1, 1)


def test_a_keeper_who_lies_gives_nobody_a_disproof_to_hold():
    votes = [Vote(seat="Cleo", choice="Bram"), Vote(seat="Dev", choice="Bram")]
    state = one_meeting(
        says("Ada", "Tower"), says("Bram", "Tower", ["Dev"]), votes=votes
    )
    checks = check_claims(state)
    assert checks[0].refuted_by == ["Cleo", "Dev"]
    assert refuters_voting_for_the_wrecker(state, checks) == (0, 0)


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
