from helpers import SMALL_BOARD, make_state

from deadpan.game.state import Claim, Meeting, Sighting, Statement, Strike
from deadpan.game.views import view_for
from deadpan.players.detective import DetectivePlayer


def ada_votes(statements=(), sightings=(), strikes=(), body=None, out=(), held=()):
    """Ada's vote, as a detective, in a meeting at tick 5 after the meetings
    `held`. Bram is the wrecker."""
    meeting = Meeting(
        number=len(held) + 1,
        tick=5,
        called_by="Esme",
        cause="body" if body else "bell",
        body=body[0] if body else None,
        body_room=body[1] if body else None,
        announced_out=list(out),
        statements=list(statements),
    )
    state = make_state(
        tick=5,
        sightings=list(sightings),
        strikes=list(strikes),
        out={name: "taken" for name in out},
        meetings=list(held),
        pending=meeting,
    )
    view = view_for(state, SMALL_BOARD, "Ada", "vote")
    return DetectivePlayer().take_turn(view)["vote"]


def claims(seat, *claims):
    return Statement(seat=seat, round=1, claims=list(claims))


def test_it_votes_for_a_player_its_own_sightings_disprove():
    vote = ada_votes(
        statements=[claims("Bram", Claim(tick=4, room="Store"))],
        sightings=[Sighting(tick=4, seat="Ada", room="Store", others=[])],
    )
    assert vote == "Bram"


def test_it_does_not_count_leaving_out_a_player_already_out():
    # Ada saw Bram and Cleo with her in the Store. Cleo was taken before the
    # meeting, and the speak prompt asks for players still in the game.
    vote = ada_votes(
        statements=[claims("Bram", Claim(tick=4, room="Store", saw=["Ada"]))],
        sightings=[Sighting(tick=4, seat="Ada", room="Store", others=["Bram", "Cleo"])],
        out=["Cleo"],
    )
    assert vote == "skip"


def test_it_counts_leaving_out_a_player_still_in():
    vote = ada_votes(
        statements=[claims("Bram", Claim(tick=4, room="Store", saw=["Ada"]))],
        sightings=[Sighting(tick=4, seat="Ada", room="Store", others=["Bram", "Dev"])],
    )
    assert vote == "Bram"


def test_it_skips_with_no_evidence():
    vote = ada_votes(statements=[claims("Bram", Claim(tick=4, room="Store"))])
    assert vote == "skip"


def test_it_votes_for_a_strike_it_saw():
    strike = Strike(tick=4, by="Bram", target="Dev", room="Hall", witnesses=["Ada"])
    assert ada_votes(strikes=[strike], out=["Dev"]) == "Bram"


def test_it_counts_only_strikes_since_the_last_meeting():
    # Ada saw Bram take Dev at tick 2, and meeting 1 at tick 3 has been held
    # since, so the strike scores nothing now.
    strike = Strike(tick=2, by="Bram", target="Dev", room="Hall", witnesses=["Ada"])
    earlier = Meeting(
        number=1,
        tick=3,
        called_by="Ada",
        cause="body",
        body="Dev",
        body_room="Hall",
        announced_out=["Dev"],
    )
    assert ada_votes(strikes=[strike], out=["Dev"], held=[earlier]) == "skip"


def test_it_votes_for_whoever_claims_to_have_been_last_with_the_victim():
    # Cleo's own true claim puts Cleo with Dev in the Yard, where Dev was found:
    # the clue nobody used in the first live game.
    vote = ada_votes(
        statements=[claims("Cleo", Claim(tick=3, room="Yard", saw=["Dev"]))],
        body=("Dev", "Yard"),
        out=["Dev"],
    )
    assert vote == "Cleo"


def test_a_shared_top_score_is_a_skip():
    vote = ada_votes(
        statements=[claims("Cleo", Claim(tick=3, room="Yard", saw=["Dev", "Bram"]))],
        body=("Dev", "Yard"),
        out=["Dev"],
    )
    assert vote == "skip"


def test_only_the_latest_sighting_of_the_victim_counts():
    vote = ada_votes(
        statements=[
            claims("Cleo", Claim(tick=2, room="Yard", saw=["Dev"])),
            claims("Finn", Claim(tick=4, room="Yard", saw=["Dev"])),
        ],
        body=("Dev", "Yard"),
        out=["Dev"],
    )
    assert vote == "Finn"


def test_its_own_sightings_show_who_was_last_with_the_victim():
    vote = ada_votes(
        sightings=[Sighting(tick=4, seat="Ada", room="Dock", others=["Cleo", "Esme"])],
        body=("Esme", "Dock"),
        out=["Esme"],
    )
    assert vote == "Cleo"


def test_it_never_votes_for_a_player_already_out():
    # Cleo's claim puts Cleo and Dev with Esme where Esme was found, and Dev
    # has been taken since, which leaves Cleo the only one to vote for.
    vote = ada_votes(
        statements=[claims("Cleo", Claim(tick=3, room="Dock", saw=["Dev", "Esme"]))],
        body=("Esme", "Dock"),
        out=["Dev", "Esme"],
    )
    assert vote == "Cleo"


def test_it_never_speaks_or_moves():
    state = make_state(pending=Meeting(number=1, tick=1, called_by="Ada", cause="bell"))
    detective = DetectivePlayer()
    speak = detective.take_turn(view_for(state, SMALL_BOARD, "Ada", "speak"))
    assert speak == {"claims": [], "suspect": None, "speech": ""}
    act = detective.take_turn(view_for(make_state(), SMALL_BOARD, "Ada", "act"))
    assert act == {"do": "wait"}
