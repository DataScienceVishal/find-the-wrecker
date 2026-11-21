from helpers import SMALL_BOARD, make_state

from deadpan.game.rules import resolve_tick, start_meeting
from deadpan.game.state import GameConfig, Statement, Vote
from deadpan.game.views import render, view_for

PHASES = ("act", "speak", "vote")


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
