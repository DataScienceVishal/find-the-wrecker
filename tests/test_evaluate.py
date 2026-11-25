import json
import re
import sys
from pathlib import Path

import pytest
from helpers import ISLAND, NAMES, SMALL_BOARD, make_state

from deadpan.evaluate import (
    evaluate_text,
    main,
    mcnemar_p,
    meeting_results,
    p_text,
    random_votes,
    refusals,
    revote,
    vote_views,
    votes_by_name,
    votes_by_place,
)
from deadpan.game.rules import deal, tally
from deadpan.game.state import Claim, GameConfig, Meeting, Sighting, Statement, Vote
from deadpan.game.transcript import TurnRecorder, save_transcript
from deadpan.game.truth import check_claims, knowable_meetings
from deadpan.game.turns import play_game
from deadpan.game.views import view_for
from deadpan.players.scripted import RandomPlayer, ScriptedPlayer
from deadpan.review import load_transcript

PILOT = Path(__file__).parent.parent / "transcripts" / "pilot"


def recorded(seed, config=None):
    recorder = TurnRecorder()
    players = recorder.wrap(
        {name: ScriptedPlayer(name, seed, ISLAND) for name in NAMES}
    )
    state = play_game(seed, config or GameConfig(), ISLAND, players)
    return {"turns": recorder.turns}, state


def first_seed_with_a_meeting():
    for seed in range(1, 50):
        record, state = recorded(seed)
        if state.meetings:
            return record, state
    raise AssertionError("no scripted game with a meeting in seeds 1 to 49")


def pilot_results():
    results, games = [], 0
    for path in sorted(PILOT.glob("*.json")):
        record, state = load_transcript(path)
        if record.get("turns"):
            games += 1
            revoted, left_out = meeting_results(record, state)
            assert left_out == []
            results.extend(revoted)
    return results, games


def met(votes, statements=(), sightings=(), out=()):
    """A meeting at tick 5 held with these votes, and each voter's vote view.

    Bram is the wrecker, as in every state from helpers.make_state.
    """
    meeting = Meeting(
        number=1,
        tick=5,
        called_by="Ada",
        cause="bell",
        announced_out=list(out),
        statements=list(statements),
    )
    state = make_state(
        tick=5,
        sightings=list(sightings),
        out=dict.fromkeys(out, "taken"),
        pending=meeting,
    )
    turns = [
        {
            "meeting": 1,
            "seat": seat,
            "phase": "vote",
            "retry_reason": None,
            "view": view_for(state, SMALL_BOARD, seat, "vote").model_dump(mode="json"),
        }
        for seat in votes
    ]
    cast = [Vote(seat=s, choice=c) for s, c in votes.items()]
    ejected = tally(cast)
    voted = meeting.model_copy(
        update={
            "votes": cast,
            "ejected": ejected,
            "ejected_role": state.role_of(ejected) if ejected else None,
        }
    )
    return {"turns": turns}, state.model_copy(
        update={"pending": None, "meetings": [voted]}
    )


def three_left(votes):
    """A meeting with only Ada, Bram and Cleo still in."""
    return met(votes, out=["Dev", "Esme", "Finn"])


def said(seat, *claims):
    return Statement(seat=seat, round=1, claims=list(claims))


# Where everyone ended tick 4: Ada with Cleo in the Store, Bram with Dev in
# the Tower, Esme alone in the Dock and Finn alone in the Hall.
TICK_4 = [
    Sighting(tick=4, seat="Ada", room="Store", others=["Cleo"]),
    Sighting(tick=4, seat="Cleo", room="Store", others=["Ada"]),
    Sighting(tick=4, seat="Bram", room="Tower", others=["Dev"]),
    Sighting(tick=4, seat="Dev", room="Tower", others=["Bram"]),
    Sighting(tick=4, seat="Esme", room="Dock", others=[]),
    Sighting(tick=4, seat="Finn", room="Hall", others=[]),
]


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
    assert revote(state, meeting, dict.fromkeys(views, "skip")) is None


def test_one_result_per_meeting_that_kept_its_turns():
    record, state = first_seed_with_a_meeting()
    results, left_out = meeting_results(record, state)
    assert left_out == []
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
    [row], [] = meeting_results(record, state)
    assert row.random_wrecker == pytest.approx(1 / 9)
    assert row.random_keeper == pytest.approx(3 / 9)


def test_the_random_votes_are_the_ones_a_random_player_casts():
    record, state = first_seed_with_a_meeting()
    for view in vote_views(record)[state.meetings[0].number].values():
        cast = {
            RandomPlayer(view.seat, seed).take_turn(view)["vote"] for seed in range(300)
        }
        assert cast == set(random_votes(view))


def test_the_pilot_random_table_is_exact():
    results, _ = pilot_results()
    # Nine meetings had four keepers voting, so 625 combinations of random
    # votes, two had three keepers (64), and seed 2's second meeting had two (9).
    wrecker = 9 * 13 / 125 + 2 * 1 / 8 + 1 / 9
    keeper = 9 * 287 / 625 + 2 * 7 / 16 + 1 / 3
    assert sum(r.random_wrecker for r in results) == pytest.approx(wrecker)
    assert sum(r.random_keeper for r in results) == pytest.approx(keeper)


def test_always_skipping_keepers_send_nobody_ashore():
    # Skip outnumbers the wrecker's one vote unless a single keeper is left,
    # and then the two tie, so this row is the floor the detective's sits on.
    record, state = three_left({"Ada": "Bram", "Bram": "Ada", "Cleo": "Bram"})
    [row], [] = meeting_results(record, state)
    assert (row.recorded, row.always_skip) == ("wrecker", "nobody")


def test_the_table_has_an_always_skip_row():
    results, games = pilot_results()
    rows = [
        " ".join(line.split())
        for line in evaluate_text(results, games).splitlines()
        if line.startswith("  always skip")
    ]
    assert rows == ["always skip 0 of 12 / 0 of 5 / 0 of 7 keeper: 0 of 12"]


def test_the_scripted_rule_casts_the_votes_scripted_keepers_cast():
    # Scripted keepers voted by this rule from these same views, so the
    # re-vote has to land where the recorded vote did, meeting by meeting.
    rows = []
    for seed in range(1, 21):
        rows += meeting_results(*recorded(seed))[0]
    assert len(rows) == 22
    assert [r.scripted_rule for r in rows] == [r.recorded for r in rows]


def test_the_scripted_rule_row_on_the_pilot():
    results, games = pilot_results()
    rows = [
        " ".join(line.split())
        for line in evaluate_text(results, games).splitlines()
        if line.startswith("  scripted rule")
    ]
    assert rows == ["scripted rule 6 of 12 / 1 of 5 / 5 of 7 keeper: 2 of 12"]


def test_without_the_callers_suspect_the_scripted_rule_sends_no_wrecker_ashore():
    # The rule's fallback backs the suspect the meeting's caller named, which in
    # the pilot came from a gpt-5-mini statement. Left to its own sightings,
    # the rule finds the wrecker in none of the 12 meetings.
    results, games = pilot_results()
    rows = [
        " ".join(line.split())
        for line in evaluate_text(results, games).splitlines()
        if line.startswith("  own sightings")
    ]
    assert rows == ["own sightings 0 of 12 / 0 of 5 / 0 of 7 keeper: 1 of 12"]


def test_the_llm_keepers_vote_for_the_wrecker_without_a_disproof_too():
    results, games = pilot_results()
    text = evaluate_text(results, games)
    assert "LLM 6 of 9, detective 9 of 9." in text
    # Pooled, then split: keepers beside a disproof holder in the same meeting,
    # and keepers in meetings where nobody held one.
    assert (
        "LLM keepers with no disproof who voted for the wrecker: 21 of 35; "
        "2 of 9 in knowable meetings, 19 of 26 in the rest."
    ) in text


def test_votes_for_each_name_are_counted_out_of_the_seats_that_could_cast_them():
    # Ada could vote for Bram or Cleo, and Cleo for Ada or Bram. Bram is the
    # wrecker, and his own vote is not a keeper's.
    record, state = three_left({"Ada": "Bram", "Bram": "Ada", "Cleo": "Ada"})
    votes, seats = votes_by_name(meeting_results(record, state)[0])
    assert dict(seats) == {("Bram", True): 2, ("Cleo", False): 1, ("Ada", False): 1}
    assert {key: n for key, n in votes.items() if n} == {
        ("Bram", True): 1,
        ("Ada", False): 1,
    }


def test_the_pilot_keepers_voted_for_an_innocent_bram_far_more_than_anyone():
    results, games = pilot_results()
    lines = evaluate_text(results, games).splitlines()
    heading = lines.index(
        "LLM keepers' votes for each player, out of the seats that could cast one:"
    )
    rows = {}
    for line in lines[heading + 1 :]:
        if not line:
            break
        name, *counts = line.split()
        rows[name] = " ".join(counts)
    assert rows["Bram"] == "innocent 7 of 17 the wrecker 14 of 15"
    assert rows["Finn"] == "innocent 0 of 27 never the wrecker"
    others = [
        re.match(r"innocent (\d+) of (\d+)", rows[name]).groups()
        for name in ("Ada", "Cleo", "Dev", "Esme", "Finn")
    ]
    assert [sum(map(int, column)) for column in zip(*others)] == [5, 105]


def test_votes_for_each_place_in_the_seat_order_are_counted_as_for_names():
    # make_state seats the names in the listed order, so Ada has place 1.
    record, state = three_left({"Ada": "Bram", "Bram": "Ada", "Cleo": "Ada"})
    votes, seats = votes_by_place(meeting_results(record, state)[0])
    assert dict(seats) == {(2, True): 2, (3, False): 1, (1, False): 1}
    assert {key: n for key, n in votes.items() if n} == {(2, True): 1, (1, False): 1}


def place_rows(text):
    rows = {}
    for line in text.splitlines():
        if line.startswith("  place "):
            words = line.split()
            rows[" ".join(words[:2])] = " ".join(words[2:])
    return rows


def test_the_counts_by_place_are_printed_only_when_the_seat_order_varies():
    record, state = three_left({"Ada": "Bram", "Bram": "Ada", "Cleo": "Ada"})
    results = meeting_results(record, state)[0]
    text = evaluate_text(results, 1)
    assert "Every game here seated the players in the same order" in text
    assert place_rows(text) == {}

    # The same meeting again in a game seated the other way round.
    turned = [
        r.model_copy(update={"seed": 2, "seat_order": r.seat_order[::-1]})
        for r in results
    ]
    text = evaluate_text(results + turned, 2)
    assert "seated the players in the same order" not in text
    rows = place_rows(text)
    assert rows["place 1"] == "innocent 1 of 1 never the wrecker"
    assert rows["place 5"] == "never innocent the wrecker 1 of 2"
    assert rows["place 6"] == "innocent 1 of 1 never the wrecker"


def test_each_meeting_keeps_the_seat_order_its_own_game_was_dealt():
    config = GameConfig(shuffle_names=True)
    orders = set()
    for seed in (102, 103, 104):
        record, state = recorded(seed, config)
        for result in meeting_results(record, state)[0]:
            assert result.seat_order == [seat.name for seat in state.seats]
            orders.add(tuple(result.seat_order))
    assert len(orders) == 3


def test_games_seated_in_the_listed_order_and_by_seed_are_refused_together():
    listed = deal(7, GameConfig(), ISLAND)
    by_seed = deal(102, GameConfig(shuffle_names=True), ISLAND)
    loaded = [
        (Path("seed-7-agents.json"), {"players": "agents"}, listed),
        (Path("seed-102-agents.json"), {"players": "agents"}, by_seed),
    ]
    (problem,) = refusals(loaded)
    assert problem == (
        "These transcripts mix games seated in the listed order with games "
        "seated by their seeds, and one table holds one way: seed-102-agents.json "
        "seated by their seeds; the rest seated in the listed order."
    )


def test_a_holder_counts_once_however_many_claims_they_disprove():
    # Bram claims the Store at ticks 3 and 4, and only Ada, who was there
    # alone both times, can tell.
    apart = [
        Sighting(tick=tick, seat="Ada", room="Store", others=[]) for tick in (3, 4)
    ] + [Sighting(tick=tick, seat="Bram", room="Tower", others=[]) for tick in (3, 4)]
    record, state = met(
        {"Ada": "Bram", "Bram": "Ada", "Cleo": "skip", "Dev": "skip"},
        statements=[
            said("Bram", Claim(tick=3, room="Store"), Claim(tick=4, room="Store"))
        ],
        sightings=apart,
        out=["Esme", "Finn"],
    )
    [row], [] = meeting_results(record, state)
    assert row.refuters == ["Ada"]
    assert (row.recorded_refuter_votes, row.detective_refuter_votes) == (1, 1)
    assert "LLM 1 of 1, detective 1 of 1." in evaluate_text([row], 1)


def test_a_keeper_who_lies_does_not_make_a_meeting_knowable():
    # Ada was in the Store, so Cleo beside her and Dev in the Tower can both
    # disprove her; Bram's own claim is true.
    record, state = met(
        dict.fromkeys(NAMES, "skip"),
        statements=[
            said("Ada", Claim(tick=4, room="Tower")),
            said("Bram", Claim(tick=4, room="Tower", saw=["Dev"])),
        ],
        sightings=TICK_4,
    )
    [row], [] = meeting_results(record, state)
    assert (row.knowable, row.refuters) == (False, [])


def test_the_detective_holder_count_is_what_the_detective_voted():
    # Bram and Finn both claim the Store. Ada and Cleo, who were there, can
    # disprove both and skip on the tie; Dev saw Bram in the Tower and can
    # disprove only him.
    record, state = met(
        dict.fromkeys(NAMES, "skip"),
        statements=[
            said("Bram", Claim(tick=4, room="Store")),
            said("Finn", Claim(tick=4, room="Store")),
        ],
        sightings=TICK_4,
    )
    [row], [] = meeting_results(record, state)
    assert row.refuters == ["Ada", "Cleo", "Dev"]
    assert row.detective_refuter_votes == 1


def without_a_vote_view(record, state):
    """The record with one keeper's vote turns in the first meeting removed."""
    meeting = state.meetings[0]
    keeper = next(v.seat for v in meeting.votes if v.seat != state.wrecker)
    dropped = (meeting.number, keeper, "vote")
    turns = [
        t for t in record["turns"] if (t["meeting"], t["seat"], t["phase"]) != dropped
    ]
    return {"turns": turns}, meeting.number, keeper


def test_a_meeting_missing_a_keeper_vote_view_is_left_out_and_named():
    record, state = first_seed_with_a_meeting()
    record, number, keeper = without_a_vote_view(record, state)
    results, left_out = meeting_results(record, state)
    assert number not in [r.meeting for r in results]
    assert left_out == [
        f"seed {state.seed} meeting {number}, which has no vote view for {keeper}"
    ]


def test_evaluate_says_which_meeting_it_left_out_and_why(tmp_path, monkeypatch, capsys):
    record, state = first_seed_with_a_meeting()
    record, number, keeper = without_a_vote_view(record, state)
    path = save_transcript(
        state, tmp_path, "scripted", {"finished": True}, record["turns"]
    )
    monkeypatch.setattr(sys, "argv", ["evaluate", str(path)])
    main()
    out = capsys.readouterr().out
    assert (
        f"Left out of the re-vote: seed {state.seed} meeting {number}, "
        f"which has no vote view for {keeper}." in out
    )
    assert f"Meetings re-voted: {len(state.meetings) - 1} from " in out
    assert " of the 1 games;" in out


def saved(folder, seed):
    record, state = recorded(seed)
    return save_transcript(
        state, folder, "scripted", {"finished": True}, record["turns"]
    )


def pilot_copy(tmp_path, seed, change, name=None):
    """A pilot transcript with `change` made to its JSON, saved in tmp_path."""
    record = json.loads((PILOT / f"seed-{seed}-agents.json").read_text("utf-8"))
    change(record)
    path = tmp_path / (name or f"seed-{seed}-agents.json")
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def evaluated(monkeypatch, capsys, *paths):
    monkeypatch.setattr(sys, "argv", ["evaluate", *map(str, paths)])
    main()
    return capsys.readouterr().out


def refused(monkeypatch, capsys, *paths):
    monkeypatch.setattr(sys, "argv", ["evaluate", *map(str, paths)])
    with pytest.raises(SystemExit) as stopped:
        main()
    assert capsys.readouterr().out == ""
    return str(stopped.value)


def test_llm_and_scripted_games_cannot_share_a_table(tmp_path, monkeypatch, capsys):
    scripted = saved(tmp_path, 1)
    pilot = [PILOT / "seed-1-agents.json", PILOT / "seed-2-agents.json"]
    assert refused(monkeypatch, capsys, *pilot, scripted) == (
        "These transcripts mix kinds of player, and one table holds one kind: "
        f"{scripted.name} by scripted players; the rest by gpt-5-mini."
    )


def test_a_run_of_scripted_games_is_labelled_for_its_players(
    tmp_path, monkeypatch, capsys
):
    out = evaluated(monkeypatch, capsys, *(saved(tmp_path, s) for s in (1, 2, 3)))
    notes, table = out.split("\n\n", 1)
    assert notes.startswith("No LLM played these games: every seat was a scripted")
    assert "LLM" not in table
    assert "Scripted keepers with no disproof who voted for the wrecker: " in out
    [played] = [
        line.split()[1:]
        for line in out.splitlines()
        if re.match(r"  scripted +\d", line)
    ]
    [rule] = [
        line.split()[2:]
        for line in out.splitlines()
        if line.startswith("  scripted rule")
    ]
    assert played == rule


def test_a_seed_saved_twice_for_the_same_players_is_refused(
    tmp_path, monkeypatch, capsys
):
    # A second game of seed 1 by gpt-5-mini, as main.py would save it beside
    # the first. Any difference in the state makes it another game.
    def played_again(record):
        record["state"]["meetings"][0]["votes"][0]["reason"] = "Another reason."

    again = pilot_copy(tmp_path, 1, played_again, "seed-1-agents-2.json")
    assert refused(monkeypatch, capsys, PILOT / "seed-1-agents.json", again) == (
        "Seed 1 is saved more than once for the same players: "
        "seed-1-agents.json, seed-1-agents-2.json. Pass one of them."
    )


def cut_off(record):
    """The game as if it had stopped before its last meeting's vote."""
    state = record["state"]
    last = state["meetings"].pop()
    state["pending"] = dict(last, votes=[], ejected=None, ejected_role=None)
    if last["ejected"] is not None:
        del state["out"][last["ejected"]]
    state["winner"], state["reason"] = None, ""
    record["finished"] = False
    record["turns"] = [
        t
        for t in record["turns"]
        if (t["meeting"], t["phase"]) != (last["number"], "vote")
    ]


@pytest.mark.parametrize(
    ("seed", "meeting", "header"),
    [
        (1, 1, "Meetings re-voted: 1 from 1 of the 2 games;"),
        (2, 2, "Meetings re-voted: 2 from 2 of the 2 games;"),
    ],
)
def test_an_unfinished_game_counts_the_meetings_that_ended(
    seed, meeting, header, tmp_path, monkeypatch, capsys
):
    stopped = pilot_copy(tmp_path, seed, cut_off)
    out = evaluated(monkeypatch, capsys, stopped, PILOT / "seed-3-agents.json")
    assert (
        "Unfinished, so counted only up to the last meeting that ended: "
        f"seed-{seed}-agents.json (meeting {meeting} cut off part way)."
    ) in out
    assert header in out


def test_games_counted_at_two_commits_get_a_note(tmp_path, monkeypatch, capsys):
    moved = pilot_copy(tmp_path, 2, lambda record: record.update(commit="abc1234"))
    out = evaluated(
        monkeypatch, capsys, PILOT / "seed-1-agents.json", moved, PILOT / "seed-3-agents.json"
    )
    assert (
        "Recorded at 2 commits: seed-2-agents.json at abc1234; the rest at fcfc8e8.\n"
        in out
    )


def test_a_skipped_game_at_another_commit_gets_no_commit_note(monkeypatch, capsys):
    # Seed 7 is skipped for having no turns, and only it was played at 5de384c.
    pilot = [PILOT / f"seed-{seed}-agents.json" for seed in (1, 2, 7)]
    out = evaluated(monkeypatch, capsys, *pilot)
    assert "Skipped, saved before turns were kept: seed-7-agents.json." in out
    assert "Recorded at" not in out


def test_the_header_counts_the_games_with_no_meeting(tmp_path, monkeypatch, capsys):
    # Seed 16's scripted keepers finish their jobs before any meeting.
    _, state = recorded(1)
    out = evaluated(monkeypatch, capsys, saved(tmp_path, 1), saved(tmp_path, 16))
    assert f"Meetings re-voted: {len(state.meetings)} from 1 of the 2 games;" in out


@pytest.mark.parametrize(
    ("p", "text"),
    [(1.0, "p = 1.000"), (0.25, "p = 0.250"), (mcnemar_p(24, 1), "p < 0.001")],
)
def test_a_p_value_below_what_three_places_show_is_given_as_a_bound(p, text):
    assert p_text(p) == text
