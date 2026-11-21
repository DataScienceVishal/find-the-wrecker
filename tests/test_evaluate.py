from pathlib import Path

import pytest
from helpers import ISLAND, NAMES

from deadpan.evaluate import (
    evaluate_text,
    mcnemar_p,
    meeting_results,
    revote,
    vote_views,
)
from deadpan.game.state import GameConfig
from deadpan.game.transcript import TurnRecorder
from deadpan.game.truth import check_claims, knowable_meetings
from deadpan.game.turns import play_game
from deadpan.players.scripted import ScriptedPlayer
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


def test_the_pilot_numbers_stay_put():
    results, games = [], 0
    for path in sorted(PILOT.glob("*.json")):
        record, state = load_transcript(path)
        if record.get("turns"):
            games += 1
            results.extend(meeting_results(record, state))
    text = evaluate_text(results, games)
    assert "Meetings re-voted: 12 from 10 games; 8 knowable, 4 not." in text
    assert "LLM 8 of 12, detective 11 of 12" in text
