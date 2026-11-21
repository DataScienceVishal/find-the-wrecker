import pytest
from helpers import SMALL_BOARD, at, make_state

from deadpan.game.referee import check_action, check_statement, check_vote
from deadpan.game.state import Meeting, Sighting


def ok(clean):
    return ("ok", clean)


def rejected(words):
    return ("rejected", words)


def assert_outcome(checked, expected):
    clean, reason = checked
    outcome, detail = expected
    if outcome == "ok":
        assert reason is None
        assert clean == detail
    else:
        assert clean is None
        assert detail in reason


# Bram is the wrecker. Ada's job "sweep" in Hall is unfinished. Everyone is in
# Hall unless the row says otherwise.
# fmt: off
ACTION_TABLE = [
    pytest.param(
        "Ada", {}, {"do": "move", "to": "Store"},
        ok({"do": "move", "to": "Store"}), id="move next door",
    ),
    pytest.param(
        "Ada", {}, {"do": "move", "to": "store"},
        ok({"do": "move", "to": "Store"}), id="room name in any case",
    ),
    pytest.param(
        "Ada", {}, {"do": "move", "to": "Tower"},
        rejected("Tower is not next to Hall"), id="move two rooms away",
    ),
    pytest.param(
        "Ada", {}, {"do": "move", "to": "Attic"},
        rejected("no room called Attic"), id="move to no such room",
    ),
    pytest.param("Ada", {}, {"do": "work"}, ok({"do": "work"}), id="work on a job here"),
    pytest.param(
        "Ada", {"positions": at(Ada="Dock")}, {"do": "work"},
        rejected("no unfinished job in Dock"), id="work with no job here",
    ),
    pytest.param("Ada", {}, {"do": "wait"}, ok({"do": "wait"}), id="wait"),
    pytest.param("Ada", {}, {"do": "ring"}, ok({"do": "ring"}), id="ring in the start room"),
    pytest.param(
        "Ada", {"positions": at(Ada="Store")}, {"do": "ring"},
        rejected("The bell is in Hall"), id="ring away from the bell",
    ),
    pytest.param(
        "Ada", {"bells_rung": ["Ada"]}, {"do": "ring"},
        rejected("already rung"), id="ring a second time",
    ),
    pytest.param(
        "Ada", {"tick": 4}, {"do": "eliminate", "target": "Bram"},
        rejected("Only the wrecker"), id="a keeper tries to strike",
    ),
    pytest.param(
        "Bram", {"tick": 4}, {"do": "eliminate", "target": "Ada"},
        ok({"do": "eliminate", "target": "Ada"}), id="strike when ready",
    ),
    pytest.param(
        "Bram", {"tick": 1}, {"do": "eliminate", "target": "Ada"},
        rejected("strike from tick 3"), id="strike too early",
    ),
    pytest.param(
        "Bram", {"tick": 2}, {"do": "eliminate", "target": "Ada"},
        ok({"do": "eliminate", "target": "Ada"}), id="strike landing in tick 3",
    ),
    pytest.param(
        "Bram", {"tick": 4, "positions": at(Ada="Store")},
        {"do": "eliminate", "target": "Ada"},
        rejected("Ada is not in Hall"), id="strike someone elsewhere",
    ),
    pytest.param(
        "Bram", {"tick": 4}, {"do": "eliminate", "target": "Bram"},
        rejected("yourself"), id="strike yourself",
    ),
    pytest.param(
        "Bram", {"tick": 4, "out": {"Cleo": "taken"}},
        {"do": "eliminate", "target": "Cleo"},
        rejected("Cleo is already out"), id="strike someone already out",
    ),
    pytest.param(
        "Bram", {}, {"do": "work"},
        rejected("no unfinished job"), id="the wrecker has no real jobs",
    ),
    pytest.param("Ada", {}, {"do": "dance"}, rejected("not an action"), id="unknown action"),
    pytest.param("Ada", {}, {}, rejected('"do"'), id="no do field"),
    pytest.param("Ada", {}, "move to Store", rejected('"do"'), id="not an object"),
]
# fmt: on


@pytest.mark.parametrize(("seat", "changes", "reply", "expected"), ACTION_TABLE)
def test_action_table(seat, changes, reply, expected):
    state = make_state(**changes)
    assert_outcome(check_action(state, SMALL_BOARD, seat, reply), expected)


def in_meeting(**changes):
    """A meeting held at tick 9, the one before at tick 4, with Dev out."""
    fields = {
        "tick": 9,
        "meetings": [Meeting(number=1, tick=4, called_by="Cleo", cause="bell")],
        "pending": Meeting(number=2, tick=9, called_by="Esme", cause="bell"),
        "out": {"Dev": "taken"},
    }
    fields.update(changes)
    return make_state(**fields)


def statement(claims=(), suspect=None, speech=""):
    return {"claims": list(claims), "suspect": suspect, "speech": speech}


# fmt: off
STATEMENT_TABLE = [
    pytest.param(
        {}, statement([{"tick": 7, "room": "Store", "saw": ["Bram"]}]),
        ok(statement([{"tick": 7, "room": "Store", "saw": ["Bram"]}])),
        id="one claim",
    ),
    pytest.param({}, statement(), ok(statement()), id="say nothing"),
    pytest.param({}, {"suspect": "Bram"}, rejected('"claims"'), id="no claims field"),
    pytest.param({}, "It was Bram.", rejected('"claims"'), id="not an object"),
    pytest.param(
        {}, statement([{"tick": 4, "room": "Store", "saw": []}]),
        rejected("ticks 5 to 9"), id="a tick before the last meeting",
    ),
    pytest.param(
        {}, statement([{"tick": 10, "room": "Store", "saw": []}]),
        rejected("ticks 5 to 9"), id="a tick not played yet",
    ),
    pytest.param(
        {}, statement([{"tick": t, "room": "Hall", "saw": []} for t in (5, 6, 7, 8)]),
        rejected("at most 3 claims"), id="four claims",
    ),
    pytest.param(
        {}, statement([{"tick": 7, "room": "Attic", "saw": []}]),
        rejected("no room called Attic"), id="no such room",
    ),
    pytest.param(
        {}, statement([{"tick": 7, "room": "Store", "saw": ["Zed"]}]),
        rejected("no player called Zed"), id="no such player",
    ),
    pytest.param(
        {}, statement([{"tick": 7, "room": "Store", "saw": ["Ada"]}]),
        rejected("cannot see yourself"), id="seeing yourself",
    ),
    pytest.param(
        {}, statement([{"tick": 7, "room": "Store", "saw": ["Dev"]}]),
        ok(statement([{"tick": 7, "room": "Store", "saw": ["Dev"]}])),
        id="seeing someone who is out now",
    ),
    pytest.param(
        {}, statement(suspect="Ada"), rejected("cannot suspect yourself"),
        id="suspecting yourself",
    ),
    pytest.param(
        {}, statement(suspect="Dev"), rejected("Dev is out"), id="suspecting someone out",
    ),
    pytest.param(
        {}, statement(suspect="bram"), ok(statement(suspect="Bram")),
        id="suspect name in any case",
    ),
    pytest.param(
        {}, statement(speech="word " * 41), rejected("at most 40 words"),
        id="a long speech",
    ),
    # Ada was alone in Hall at tick 6, and claims to have been in Tower with
    # Finn. The referee lets the lie through: it checks form, never truth.
    pytest.param(
        {"sightings": [Sighting(tick=6, seat="Ada", room="Hall")]},
        statement([{"tick": 6, "room": "Tower", "saw": ["Finn"]}]),
        ok(statement([{"tick": 6, "room": "Tower", "saw": ["Finn"]}])),
        id="a false claim is allowed",
    ),
]
# fmt: on


@pytest.mark.parametrize(("changes", "reply", "expected"), STATEMENT_TABLE)
def test_statement_table(changes, reply, expected):
    state = in_meeting(**changes)
    assert_outcome(check_statement(state, SMALL_BOARD, "Ada", reply), expected)


# fmt: off
VOTE_TABLE = [
    pytest.param({"vote": "Bram"}, ok({"vote": "Bram", "reason": ""}), id="a player"),
    pytest.param({"vote": "bram"}, ok({"vote": "Bram", "reason": ""}), id="name in any case"),
    pytest.param({"vote": "skip"}, ok({"vote": "skip", "reason": ""}), id="skip"),
    pytest.param({"vote": "Skip"}, ok({"vote": "skip", "reason": ""}), id="Skip"),
    pytest.param({"vote": "Ada"}, rejected("yourself"), id="yourself"),
    pytest.param({"vote": "Dev"}, rejected("Dev is out"), id="someone out"),
    pytest.param({"vote": "Zed"}, rejected("no player called Zed"), id="no such player"),
    pytest.param({}, rejected('"vote"'), id="no vote field"),
    pytest.param(
        {"vote": "Bram", "reason": "word " * 21},
        rejected("at most 20 words"), id="a long reason",
    ),
]
# fmt: on


@pytest.mark.parametrize(("reply", "expected"), VOTE_TABLE)
def test_vote_table(reply, expected):
    assert_outcome(check_vote(in_meeting(), "Ada", reply), expected)
