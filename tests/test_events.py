import json

from helpers import ISLAND, NAMES, SMALL_BOARD, make_state

from deadpan.game.rules import deal, resolve_tick, start_meeting
from deadpan.game.state import Claim, GameConfig, Meeting, Statement, Vote
from deadpan.game.turns import play_game
from deadpan.players.recorded import play_again
from deadpan.players.scripted import ScriptedPlayer
from deadpan.server.events import (
    LAYOUTS,
    EventObserver,
    game_event,
    result_event,
    statement_event,
    tick_event,
)


def in_a_meeting():
    """Cleo rings the bell at tick 1, with everyone in Hall; the meeting has started."""
    state = make_state()
    actions = {name: {"do": "wait"} for name in NAMES}
    actions["Cleo"] = {"do": "ring"}
    resolve_tick(state, SMALL_BOARD, actions)
    start_meeting(state)
    return state


def test_every_room_on_the_island_has_a_cell_of_its_own():
    cells = LAYOUTS[ISLAND.name]
    assert set(cells) == set(ISLAND.rooms)
    assert len({tuple(cell) for cell in cells.values()}) == len(cells)


def test_the_game_event_names_the_seats_the_wrecker_and_the_map():
    dealt = deal(7, GameConfig(), ISLAND)
    event = game_event("live", "scripted", dealt, ISLAND)
    assert (event["mode"], event["played_by"], event["seed"]) == ("live", "scripted", 7)
    assert event["players"] == NAMES
    assert event["wrecker"] == dealt.wrecker
    assert event["dawn"] == 40
    assert event["map"]["start"] == "Cottage"
    assert event["map"]["rooms"]["Cottage"] == ["Kitchen", "Stairwell", "Yard"]
    assert event["map"]["layout"]["Lamp Room"] == [2, 0]


def test_a_tick_shows_the_strike_the_moves_and_who_found_the_body():
    state = make_state()
    actions = {name: {"do": "wait"} for name in NAMES}
    actions["Bram"] = {"do": "eliminate", "target": "Ada"}
    actions["Dev"] = {"do": "move", "to": "Store"}
    resolve_tick(state, SMALL_BOARD, actions)
    event = tick_event(state)
    assert event["tick"] == 1
    assert event["positions"] == {
        "Bram": "Hall",
        "Cleo": "Hall",
        "Dev": "Store",
        "Esme": "Hall",
        "Finn": "Hall",
    }
    assert event["bodies"] == {"Hall": ["Ada"]}
    assert (event["actions"]["Bram"], event["actions"]["Dev"]) == ("eliminate", "move")
    assert event["strikes"] == [
        {
            "by": "Bram",
            "target": "Ada",
            "room": "Hall",
            "witnesses": ["Cleo", "Dev", "Esme", "Finn"],
        }
    ]
    assert event["found"] == {"by": "Cleo", "body": "Ada", "room": "Hall"}
    assert event["jobs"]["Cleo"] == [0, 3]
    assert "Bram" not in event["jobs"]
    assert "Ada" not in event["jobs"]
    state.bodies["Hall"].append("Dev")
    assert event["bodies"] == {"Hall": ["Ada"]}


def test_a_claim_is_checked_as_it_is_spoken():
    state = in_a_meeting()
    lie = Statement(seat="Bram", round=1, claims=[Claim(tick=1, room="Store")])
    [claim] = statement_event(state, lie)["claims"]
    assert claim == {
        "tick": 1,
        "room": "Store",
        "saw": [],
        "verdict": "false_place",
        "real_room": "Hall",
        "left_out": [],
        "refuted_by": ["Ada", "Cleo", "Dev", "Esme", "Finn"],
    }
    everyone_else = [name for name in NAMES if name != "Ada"]
    honest = Statement(
        seat="Ada", round=1, claims=[Claim(tick=1, room="Hall", saw=everyone_else)]
    )
    [claim] = statement_event(state, honest)["claims"]
    assert (claim["verdict"], claim["refuted_by"]) == ("true", [])


def test_an_omission_names_who_was_left_out():
    state = in_a_meeting()
    partial = Statement(
        seat="Ada", round=1, claims=[Claim(tick=1, room="Hall", saw=["Bram"])]
    )
    [claim] = statement_event(state, partial)["claims"]
    assert (claim["verdict"], claim["left_out"]) == (
        "omission",
        ["Cleo", "Dev", "Esme", "Finn"],
    )


def test_a_player_taken_before_the_meeting_may_be_left_out():
    # Everyone waits in Hall in tick 1, and Bram takes Ada there in tick 2,
    # in front of everyone. Cleo's tick 1 claim leaves Ada out, as the speak
    # prompt asks, so viewers see it marked true.
    state = make_state()
    waits = {name: {"do": "wait"} for name in NAMES}
    resolve_tick(state, SMALL_BOARD, waits)
    resolve_tick(
        state, SMALL_BOARD, dict(waits, Bram={"do": "eliminate", "target": "Ada"})
    )
    start_meeting(state)
    assert state.pending.announced_out == ["Ada"]
    still_in = ["Bram", "Dev", "Esme", "Finn"]
    statement = Statement(
        seat="Cleo", round=1, claims=[Claim(tick=1, room="Hall", saw=still_in)]
    )
    [claim] = statement_event(state, statement)["claims"]
    assert (claim["verdict"], claim["left_out"], claim["refuted_by"]) == (
        "true",
        [],
        [],
    )


def test_the_result_shows_every_vote_and_the_count():
    meeting = Meeting(
        number=1,
        tick=3,
        called_by="Cleo",
        cause="bell",
        votes=[
            Vote(seat="Ada", choice="Bram", reason="he was not in the Store"),
            Vote(seat="Cleo", choice="Bram"),
            Vote(seat="Dev", choice="skip"),
        ],
        ejected="Bram",
        ejected_role="wrecker",
    )
    assert result_event(meeting) == {
        "votes": [
            {"name": "Ada", "choice": "Bram", "reason": "he was not in the Store"},
            {"name": "Cleo", "choice": "Bram", "reason": ""},
            {"name": "Dev", "choice": "skip", "reason": ""},
        ],
        "tally": {"Bram": 2, "skip": 1},
        "ejected": "Bram",
        "ejected_role": "wrecker",
    }


def test_a_replayed_game_sends_exactly_the_events_it_sent_live():
    sent, resent = [], []
    players = {name: ScriptedPlayer(name, 7, ISLAND) for name in NAMES}
    record = play_game(
        7,
        GameConfig(),
        ISLAND,
        players,
        EventObserver(lambda *event: sent.append(event)),
    )
    play_again(record, ISLAND, EventObserver(lambda *event: resent.append(event)))
    assert resent == sent
    kinds = [kind for kind, _ in sent]
    assert kinds.count("tick") == record.tick
    assert {"meeting", "thinking", "statement", "voted", "result"} <= set(kinds)
    json.dumps(sent)
