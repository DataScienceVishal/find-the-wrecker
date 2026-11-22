from pathlib import Path

import pytest
from helpers import ISLAND, NAMES, SMALL_BOARD, make_state

from deadpan.evaluate import (
    evaluate_text,
    mcnemar_p,
    meeting_results,
    random_votes,
    revote,
    vote_views,
)
from deadpan.game.state import GameConfig, Meeting, Vote
from deadpan.game.transcript import TurnRecorder
from deadpan.game.truth import check_claims, knowable_meetings
from deadpan.game.turns import play_game
from deadpan.game.views import view_for
from deadpan.players.scripted import RandomPlayer, ScriptedPlayer
from deadpan.review import load_transcript

PILOT = Path(__file__).parent.parent / "transcripts" / "pilot"


def recorded(seed):
    recorder = TurnRecorder()
    players = recorder.wrap(
        {name: ScriptedPlayer(name, seed, ISLAND) for name in NAMES}
    )
    state = play_game(seed, GameConfig(), ISLAND, players)
    return {"turns": recorder.turns}, state


def first_seed_with_a_meeting():
    for seed in range(1, 50):
        record, state = recorded(seed)
        if state.meetings:
            return record, state
    raise AssertionError("no scripted game with a meeting in seeds 1 to 49")


def three_left(votes):
    """A meeting with only Ada, Bram and Cleo still in, and their vote views.

    Bram is the wrecker, as in every state from helpers.make_state.
    """
    out = ["Dev", "Esme", "Finn"]
    meeting = Meeting(
        number=1, tick=5, called_by="Ada", cause="bell", announced_out=out
    )
    state = make_state(tick=5, out=dict.fromkeys(out, "taken"), pending=meeting)
    turns = [
        {
            "meeting": 1,
            "seat": seat,
            "phase": "vote",
            "retry_reason": None,
            "view": view_for(state, SMALL_BOARD, seat, "vote").model_dump(mode="json"),
        }
        for seat in ("Ada", "Bram", "Cleo")
    ]
    voted = meeting.model_copy(
        update={"votes": [Vote(seat=s, choice=c) for s, c in votes.items()]}
    )
    return {"turns": turns}, state.model_copy(
        update={"pending": None, "meetings": [voted]}
    )


@pytest.mark.parametrize(
    ("only_one", "only_other", "p"),
    [(0, 0, 1.0), (3, 0, 0.25), (5, 0, 0.0625), (6, 1, 0.125)],
)
def test_mcnemar_p(only_one, only_other, p):
    assert mcnemar_p(only_one, only_other) == pytest.approx(p)


def test_a_retry_does_not_replace_the_first_vote_view():
    record, _ = first_seed_with_a_meeting()
    first = next(t for t in record["turns"] if t["phase"] == "vote")
    retry = dict(first, view=dict(first["view"], retry_reason="try again"))
    record["turns"].append(retry)
    views = vote_views(record)
    assert views[first["meeting"]][first["seat"]].retry_reason is None


def test_keepers_who_all_skip_send_nobody_ashore():
    record, state = first_seed_with_a_meeting()
    meeting = state.meetings[0]
    views = vote_views(record)[meeting.number]
    assert revote(state, meeting, views, lambda seat, view: "skip") is None


def test_one_result_per_meeting_that_kept_its_turns():
    record, state = first_seed_with_a_meeting()
    results = meeting_results(record, state)
    assert [r.meeting for r in results] == [m.number for m in state.meetings]
    knowable = set(knowable_meetings(check_claims(state)))
    assert {r.meeting for r in results if r.knowable} == knowable
    for r in results:
        assert 0.0 <= r.random_wrecker + r.random_keeper <= 1.0


def test_random_keepers_are_counted_exactly():
    # Ada and Cleo each pick from two names and skip, so there are nine equally
    # likely pairs of votes. With Bram's vote for Ada, both voting Bram sends
    # him ashore, and any pair with Cleo voting Ada sends Ada.
    record, state = three_left({"Ada": "skip", "Bram": "Ada", "Cleo": "skip"})
    [result] = meeting_results(record, state)
    assert result.random_wrecker == pytest.approx(1 / 9)
    assert result.random_keeper == pytest.approx(3 / 9)


def test_the_random_votes_are_the_ones_a_random_player_casts():
    record, state = first_seed_with_a_meeting()
    for view in vote_views(record)[state.meetings[0].number].values():
        cast = {
            RandomPlayer(view.seat, seed).take_turn(view)["vote"] for seed in range(300)
        }
        assert cast == set(random_votes(view))


def test_the_pilot_random_table_is_exact():
    results = []
    for path in sorted(PILOT.glob("*.json")):
        record, state = load_transcript(path)
        if record.get("turns"):
            results.extend(meeting_results(record, state))
    # Nine meetings had four keepers voting, so 625 combinations of random
    # votes, two had three keepers (64), and seed 2's second meeting had two (9).
    wrecker = 9 * 13 / 125 + 2 * 1 / 8 + 1 / 9
    keeper = 9 * 287 / 625 + 2 * 7 / 16 + 1 / 3
    assert sum(r.random_wrecker for r in results) == pytest.approx(wrecker)
    assert sum(r.random_keeper for r in results) == pytest.approx(keeper)


def test_the_pilot_numbers_stay_put():
    results, games = [], 0
    for path in sorted(PILOT.glob("*.json")):
        record, state = load_transcript(path)
        if record.get("turns"):
            games += 1
            results.extend(meeting_results(record, state))
    text = evaluate_text(results, games)
    assert "Meetings re-voted: 12 from 10 games; 5 knowable, 7 not." in text
    assert "LLM 6 of 9, detective 9 of 9" in text
