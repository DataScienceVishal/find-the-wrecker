import json
from pathlib import Path
from typing import get_args

from helpers import SMALL_BOARD, make_state
from pydantic import BaseModel

from deadpan.evaluate import random_votes
from deadpan.game.rules import resolve_tick, start_meeting
from deadpan.game.state import GameConfig, Statement, Vote
from deadpan.game.views import View, render, view_for
from deadpan.players.detective import choose
from deadpan.review import load_transcript

PHASES = ("act", "speak", "vote")
PILOT = Path(__file__).parent.parent / "transcripts" / "pilot"

# Every field a View holds, nested classes included. The detective and the
# random voters read the View itself, not the prompt rendered from it, so a
# field the prompt never shows still reaches them. A new field here has to be
# checked for what it tells a keeper before this list is changed.
VIEW_FIELDS = {
    "View": [
        "seat",
        "role",
        "players",
        "phase",
        "tick",
        "room",
        "exits",
        "bell_room",
        "here",
        "bodies_here",
        "jobs",
        "cover",
        "seen",
        "witnessed",
        "my_strikes",
        "ready_at",
        "bell_left",
        "known_out",
        "meetings",
        "meeting_now",
        "retry_reason",
    ],
    "JobLine": ["label", "room", "needed", "done"],
    "Sighting": ["tick", "seat", "room", "others", "bodies"],
    "Strike": ["tick", "by", "target", "room", "witnesses"],
    "Meeting": [
        "number",
        "tick",
        "called_by",
        "cause",
        "body",
        "body_room",
        "announced_out",
        "statements",
        "votes",
        "ejected",
        "ejected_role",
    ],
    "Statement": ["seat", "round", "claims", "suspect", "speech", "fallback"],
    "Claim": ["tick", "room", "saw"],
    # A past vote's reason is never rendered: a keeper is shown how each
    # player voted, not why. See the pilot test below.
    "Vote": ["seat", "choice", "reason", "fallback"],
}


def wait_except(state, **chosen):
    return {name: chosen.get(name, {"do": "wait"}) for name in state.still_in()}


def before_the_strike_is_found():
    """Bram takes Ada out in the Tower at tick 3. Nobody sees it or finds her."""
    state = make_state()
    move = {"do": "move", "to": "Store"}
    resolve_tick(state, SMALL_BOARD, wait_except(state, Ada=move, Bram=move, Dev=move))
    move = {"do": "move", "to": "Tower"}
    resolve_tick(state, SMALL_BOARD, wait_except(state, Ada=move, Bram=move))
    strike = {"do": "eliminate", "target": "Ada"}
    resolve_tick(state, SMALL_BOARD, wait_except(state, Bram=strike))
    assert state.pending is None
    return state


def during_the_meeting():
    """Cleo rings the bell at tick 4, and has made the first statement."""
    state = before_the_strike_is_found()
    resolve_tick(state, SMALL_BOARD, wait_except(state, Cleo={"do": "ring"}))
    start_meeting(state)
    state.pending.statements.append(
        Statement(seat="Cleo", round=1, suspect="Dev", speech="Dev was in the Store.")
    )
    return state


def with_cleo_as_the_wrecker(state):
    swapped = state.model_copy(deep=True)
    swapped.wrecker = "Cleo"
    for seat in swapped.seats:
        if seat.name in ("Bram", "Cleo"):
            seat.role = "wrecker" if seat.name == "Cleo" else "keeper"
    return swapped


def test_who_the_wrecker_is_never_reaches_a_keepers_prompt():
    for state in (before_the_strike_is_found(), during_the_meeting()):
        swapped = with_cleo_as_the_wrecker(state)
        for phase in PHASES:
            for keeper in ("Dev", "Esme", "Finn"):
                original = render(view_for(state, SMALL_BOARD, keeper, phase))
                after_swap = render(view_for(swapped, SMALL_BOARD, keeper, phase))
                assert original == after_swap, (keeper, phase)


def test_the_swap_does_change_the_wrecker_own_prompt():
    # The control for the test above: if the swap changed nothing anywhere,
    # that test could not fail.
    state = during_the_meeting()
    swapped = with_cleo_as_the_wrecker(state)
    assert render(view_for(state, SMALL_BOARD, "Bram", "act")) != render(
        view_for(swapped, SMALL_BOARD, "Bram", "act")
    )


def test_a_keeper_sees_none_of_the_wrecker_own_knowledge():
    state = during_the_meeting()
    for phase in PHASES:
        view = view_for(state, SMALL_BOARD, "Esme", phase)
        assert view.my_strikes == []
        assert view.cover == []
        assert view.ready_at is None


def test_the_wrecker_sees_its_strikes_and_cover():
    view = view_for(during_the_meeting(), SMALL_BOARD, "Bram", "act")
    assert [s.target for s in view.my_strikes] == ["Ada"]
    assert len(view.cover) == 3
    assert view.ready_at == 3 + GameConfig().cooldown


def test_each_player_sees_exactly_their_own_sightings():
    state = during_the_meeting()
    for name in state.still_in():
        view = view_for(state, SMALL_BOARD, name, "act")
        assert view.seen == [s for s in state.sightings if s.seat == name]


def test_an_unseen_strike_stays_hidden_until_a_meeting_announces_it():
    state = before_the_strike_is_found()
    for keeper in ("Cleo", "Dev", "Esme", "Finn"):
        view = view_for(state, SMALL_BOARD, keeper, "act")
        assert view.witnessed == []
        assert "Ada" not in view.known_out
        assert all("Ada" not in s.bodies for s in view.seen)
    state = during_the_meeting()
    assert view_for(state, SMALL_BOARD, "Esme", "speak").known_out == {"Ada": "taken"}


def test_a_vote_view_holds_no_votes():
    state = during_the_meeting()
    state.pending.votes.append(Vote(seat="Dev", choice="Cleo"))
    view = view_for(state, SMALL_BOARD, "Esme", "vote")
    assert view.meeting_now.votes == []
    assert "Dev for Cleo" not in render(view)


def test_the_meeting_now_shows_the_statements_so_far():
    view = view_for(during_the_meeting(), SMALL_BOARD, "Esme", "speak")
    assert [s.seat for s in view.meeting_now.statements] == ["Cleo"]
    assert '"Dev was in the Store."' in render(view)


def test_a_keeper_sees_only_their_own_jobs():
    state = make_state()
    view = view_for(state, SMALL_BOARD, "Ada", "act")
    assert [j.label for j in view.jobs] == [
        "sweep the floor",
        "count the stores",
        "light the lamp",
    ]


def test_a_prompt_has_its_five_blocks_in_order():
    text = render(view_for(during_the_meeting(), SMALL_BOARD, "Esme", "speak"))
    titles = [
        "RULES",
        "YOU (only you see this)",
        "WHAT YOU HAVE SEEN (only you)",
        "MEETINGS SO FAR (everyone)",
        "YOUR TURN",
    ]
    positions = [text.index(title) for title in titles]
    assert positions == sorted(positions)
    assert "Claims may be about ticks 1 to 4." in text
    assert "a body is not someone you saw" in text


def test_a_view_does_not_change_when_the_meeting_goes_on():
    state = during_the_meeting()
    view = view_for(state, SMALL_BOARD, "Esme", "speak")
    state.pending.statements.append(Statement(seat="Dev", round=1))
    assert [s.seat for s in view.meeting_now.statements] == ["Cleo"]


def classes_in(annotation) -> list[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    return [found for arg in get_args(annotation) for found in classes_in(arg)]


def test_the_view_holds_only_the_fields_reviewed_for_leaks():
    fields, waiting = {}, [View]
    while waiting:
        cls = waiting.pop()
        if cls.__name__ not in fields:
            fields[cls.__name__] = list(cls.model_fields)
            for field in cls.model_fields.values():
                waiting.extend(classes_in(field.annotation))
    assert fields == VIEW_FIELDS


def test_no_recorded_keeper_view_holds_more_than_its_keeper_saw():
    # The re-vote reads these views, so each is checked against the game's
    # record: the keeper's own sightings and the strikes it saw, up to the
    # meeting, and the public record of the meetings.
    for path in sorted(PILOT.glob("*.json")):
        record, state = load_transcript(path)
        meetings = {m.number: m for m in state.meetings}
        for turn in record.get("turns", []):
            if turn["seat"] == state.wrecker:
                continue
            where = (path.name, turn["meeting"], turn["seat"], turn["phase"])
            view = View.model_validate(turn["view"])
            # Loading drops any key the View does not have, so the file is
            # compared too: it must hold the reviewed fields and nothing else.
            assert view.model_dump(mode="json") == turn["view"], where
            meeting = meetings[turn["meeting"]]
            own = {s.tick: s for s in state.sightings if s.seat == view.seat}
            assert (view.seat, view.role) == (turn["seat"], "keeper"), where
            assert (view.cover, view.my_strikes, view.ready_at) == ([], [], None), where
            assert view.seen == [s for t, s in own.items() if t <= meeting.tick], where
            assert view.here == own[meeting.tick].others, where
            assert view.witnessed == [
                s
                for s in state.strikes
                if view.seat in s.witnesses and s.tick <= meeting.tick
            ], where
            assert view.meetings == [
                m for m in state.meetings if m.number < meeting.number
            ], where
            assert set(view.known_out) == set(meeting.announced_out), where
            now = view.meeting_now
            assert (now.votes, now.ejected, now.ejected_role) == ([], None, None), where
            filled_in_later = {"statements", "votes", "ejected", "ejected_role"}
            assert now.model_dump(exclude=filled_in_later) == meeting.model_dump(
                exclude=filled_in_later
            ), where
            # A speaker has heard the statements before its own and no more; a
            # voter has heard them all.
            heard = len(now.statements)
            assert now.statements == meeting.statements[:heard], where
            if view.phase == "speak":
                assert meeting.statements[heard].seat == view.seat, where
            else:
                assert heard == len(meeting.statements), where
            # Whatever else the view holds must not name the wrecker at all.
            rest = view.model_dump(
                exclude={
                    "players",
                    "seen",
                    "here",
                    "witnessed",
                    "meetings",
                    "known_out",
                    "meeting_now",
                }
            )
            assert state.wrecker not in json.dumps(rest), where
            # Past vote reasons are the one thing above that the keeper never
            # saw, and in seeds 2 and 5 they include the wrecker's. The re-vote
            # must not read them.
            if view.phase == "vote":
                blank = view.model_copy(deep=True)
                for past in blank.meetings:
                    for vote in past.votes:
                        vote.reason = ""
                assert choose(blank) == choose(view), where
                assert random_votes(blank) == random_votes(view), where
