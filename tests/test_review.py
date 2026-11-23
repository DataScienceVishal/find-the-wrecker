import json
import shutil
import sys
from pathlib import Path

import pytest
from helpers import ISLAND, NAMES

from deadpan import evaluate, review
from deadpan.game.state import GameConfig
from deadpan.game.table import render_game
from deadpan.game.transcript import TurnRecorder, save_transcript
from deadpan.game.turns import play_game
from deadpan.players.scripted import ScriptedPlayer
from deadpan.review import TranscriptError, load_games, load_transcript, replay_text

PILOT = Path(__file__).parent.parent / "transcripts" / "pilot"
# Seed 7, the first game gpt-5-mini played.
SEED_7 = PILOT / "seed-7-agents.json"


def saved_scripted_game(folder, seed=7):
    recorder = TurnRecorder()
    players = recorder.wrap(
        {name: ScriptedPlayer(name, seed, ISLAND) for name in NAMES}
    )
    state = play_game(seed, GameConfig(), ISLAND, players)
    path = save_transcript(
        state, folder, "scripted", {"finished": True}, recorder.turns
    )
    return state, path


def edited(tmp_path, change, seed=1):
    """A copy of a pilot transcript, with `change` made to its JSON."""
    record = json.loads((PILOT / f"seed-{seed}-agents.json").read_text("utf-8"))
    change(record)
    path = tmp_path / f"seed-{seed}-edited.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def run(command, monkeypatch, capsys, *paths):
    monkeypatch.setattr(sys, "argv", ["command", *map(str, paths)])
    command()
    return capsys.readouterr().out


def test_a_replay_prints_the_same_record_as_the_game(tmp_path):
    state, path = saved_scripted_game(tmp_path)
    record, loaded = load_transcript(path)
    assert loaded == state
    text = replay_text(record, loaded, ISLAND, turns=False)
    assert text.startswith("Played by scripted, at commit")
    assert render_game(state, ISLAND) in text


def test_a_replay_with_turns_shows_every_prompt_and_reply(tmp_path):
    _, path = saved_scripted_game(tmp_path)
    record, state = load_transcript(path)
    text = replay_text(record, state, ISLAND, turns=True)
    for turn in record["turns"]:
        assert turn["prompt"] in text
        assert f"REPLY: {json.dumps(turn['reply'])}" in text


def test_a_transcript_from_before_turns_were_kept_still_replays():
    record, state = load_transcript(SEED_7)
    text = replay_text(record, state, ISLAND, turns=True)
    assert "10 calls, 7,372 tokens in, 4,152 out, 0.0101 USD" in text
    assert "Bram was sent ashore, and was a keeper." in text
    assert "saved before they were recorded" in text


def test_totals_add_up_the_games(tmp_path):
    from deadpan.game.truth import check_claims, verdicts
    from deadpan.review import totals_text

    _, first = saved_scripted_game(tmp_path)
    _, second = saved_scripted_game(tmp_path)
    states = [load_transcript(first)[1], load_transcript(second)[1]]
    keeper_true = sum(verdicts(check_claims(s))["keepers"]["true"] for s in states)
    meetings = sum(len(s.meetings) for s in states)
    text = totals_text(states)
    assert text.startswith("All 2 games together:")
    assert f"Claims by the keepers: {keeper_true} true" in text
    assert f"of {meetings}." in text


def test_every_pilot_transcript_loads():
    loaded = [load_transcript(path) for path in sorted(PILOT.glob("*.json"))]
    assert len(loaded) == 11
    # Seed 7 was saved before turns were recorded, and stays the old format.
    record, _ = load_transcript(SEED_7)
    assert ("format" in record, record.get("turns")) == (False, None)


def test_a_game_with_no_meeting_needs_no_turns(tmp_path):
    # The recorder keeps speak and vote turns only, and seed 16's scripted
    # keepers finish their jobs before any meeting is called.
    state, path = saved_scripted_game(tmp_path, seed=16)
    assert state.meetings == []
    record, _ = load_transcript(path)
    assert (record["format"], record["turns"]) == (2, [])


@pytest.mark.parametrize("command", [review.truth, evaluate.main])
def test_a_transcript_passed_twice_counts_once(command, tmp_path, monkeypatch, capsys):
    first, second = PILOT / "seed-1-agents.json", PILOT / "seed-2-agents.json"
    copy = tmp_path / "copy.json"
    shutil.copy(first, copy)
    out = run(command, monkeypatch, capsys, first, copy, second, first)
    assert out.startswith(
        f"Dropped {copy}: it holds the same game as {first}.\n"
        f"Dropped {first}: it was passed twice.\n"
    )
    if command is review.truth:
        assert "All 2 games together:" in out
    else:
        assert "Meetings re-voted: 3 from 2 of the 2 games;" in out


def test_a_copy_saved_with_other_details_is_still_the_same_game(tmp_path):
    record = json.loads((PILOT / "seed-1-agents.json").read_text("utf-8"))
    record["commit"] = "0000000"
    copy = tmp_path / "resaved.json"
    copy.write_text(json.dumps(record, indent=4), encoding="utf-8")
    games, dropped = load_games([PILOT / "seed-1-agents.json", copy])
    assert len(games) == 1
    assert dropped == [
        f"Dropped {copy}: it holds the same game as {PILOT / 'seed-1-agents.json'}."
    ]


def a_later_format(record):
    record["format"] = 3


def strip_turns(record):
    record["turns"] = []


def another_wrecker(record):
    state = record["state"]
    state["wrecker"] = next(s["name"] for s in state["seats"] if s["role"] == "keeper")


def nobody_ejected(record):
    record["state"]["meetings"][0]["ejected"] = None


def swapped_views(record):
    first, second = record["turns"][:2]
    first["view"], second["view"] = second["view"], first["view"]


def misfiled_phase(record):
    record["turns"][0]["phase"] = "vote"


def lost_sighting(record):
    sightings = record["state"]["sightings"]
    sightings.remove(
        next(s for s in sightings if (s["seat"], s["tick"]) == ("Esme", 5))
    )


def sightings_cut_back_with_the_tick(record):
    # Bram's vote view, made to look as if it came at tick 8, not tick 10.
    view = record["turns"][4]["view"]
    view["tick"] = 8
    view["seen"] = [s for s in view["seen"] if s["tick"] <= 8]


def someone_else_out(record):
    record["turns"][4]["view"]["known_out"]["Cleo"] = "taken"


def a_claim_moved(record):
    # Turn 6 is Cleo's vote, and the second statement is Bram's.
    record["turns"][5]["view"]["meeting_now"]["statements"][1]["claims"][0]["room"] = (
        "Kitchen"
    )


def a_statement_hidden_from_a_voter(record):
    del record["turns"][5]["view"]["meeting_now"]["statements"][3]


def a_statement_hidden_from_a_speaker(record):
    # Turn 3 is Cleo speaking after Esme and Bram; this view shows only Esme.
    statements = record["turns"][2]["view"]["meeting_now"]["statements"]
    del statements[1:]


def a_speaker_shown_what_came_after(record):
    # Turn 3 is Cleo speaking; this view also shows her own statement and Dev's.
    meeting = record["state"]["meetings"][0]
    record["turns"][2]["view"]["meeting_now"]["statements"] = meeting["statements"]


def a_meeting_never_held(record):
    record["turns"][0]["meeting"] = 2
    record["turns"][0]["view"]["meeting_now"]["number"] = 2


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (a_later_format, "format 3 is not one this code reads"),
        (strip_turns, "it is format 2 and has meetings but no turns"),
        (
            another_wrecker,
            "its seats make Bram the wrecker, but its wrecker field names Ada",
        ),
        (nobody_ejected, "meeting 1's votes send Bram ashore, but it records nobody"),
        (swapped_views, "turn 1 is filed under Esme but holds Bram's view"),
        (
            misfiled_phase,
            "turn 1 is filed as meeting 1's vote but holds meeting 1's speak view",
        ),
        (
            lost_sighting,
            "Esme claims tick 5 in meeting 1, with no sighting of Esme then",
        ),
        (
            sightings_cut_back_with_the_tick,
            "turn 5's view differs from the game in its sightings",
        ),
        (
            someone_else_out,
            "turn 5's view differs from the game in its list of players out",
        ),
        (a_claim_moved, "turn 6's view differs from the game in its statements"),
        (
            a_statement_hidden_from_a_voter,
            "turn 6's view differs from the game in its statements",
        ),
        (
            a_statement_hidden_from_a_speaker,
            "turn 3's view differs from the game in its statements",
        ),
        (
            a_speaker_shown_what_came_after,
            "turn 3's view differs from the game in its statements",
        ),
        (
            a_meeting_never_held,
            "turn 1 is filed under meeting 2, which the game does not hold",
        ),
    ],
)
def test_a_transcript_that_does_not_add_up_is_refused(tmp_path, change, problem):
    path = edited(tmp_path, change)
    with pytest.raises(TranscriptError) as refused:
        load_transcript(path)
    message = str(refused.value)
    assert message.startswith(f"{path} cannot be counted: ")
    assert problem in message


def holders_sightings_blanked(record):
    # Bram and Finn are the two keepers whose own sightings disprove Esme's
    # claim. With these views the detective votes for her in neither seat.
    for turn in record["turns"]:
        if turn["phase"] == "vote" and turn["seat"] in ("Bram", "Finn"):
            turn["view"]["seen"] = []


def test_a_vote_view_edited_after_the_game_is_refused(tmp_path):
    path = edited(tmp_path, holders_sightings_blanked, seed=10)
    with pytest.raises(TranscriptError) as refused:
        load_transcript(path)
    # Turns 7 and 8 are Bram's vote and its retry, and turn 12 is Finn's vote.
    assert str(refused.value) == (
        f"{path} cannot be counted: "
        "turn 7's view differs from the game in its sightings; "
        "turn 8's view differs from the game in its sightings; "
        "turn 12's view differs from the game in its sightings."
    )


def stopped_in_devs_turn(record):
    """Seed 1 as if it had stopped while Dev, the last to speak in meeting 1,
    was being asked again after a rejected reply: his turn is recorded and his
    statement never made."""
    state = record["state"]
    [meeting] = state["meetings"]
    meeting["statements"].pop()
    del state["out"][meeting["ejected"]]
    state["meetings"] = []
    state["pending"] = dict(meeting, votes=[], ejected=None, ejected_role=None)
    state["winner"], state["reason"] = None, ""
    record["finished"] = False
    record["turns"] = [t for t in record["turns"] if t["phase"] == "speak"]


def test_a_speaker_cut_off_in_the_meeting_under_way_still_loads(tmp_path):
    record, state = load_transcript(edited(tmp_path, stopped_in_devs_turn))
    assert (state.winner, len(state.pending.statements)) == (None, 3)
    assert record["turns"][-1]["seat"] == "Dev"


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "JSONDecodeError: Expecting value"),
        ('{"state": {"seed": 1, "seats": [', "JSONDecodeError: Expecting value"),
        ("[]", "TypeError: list indices must be integers"),
        ('{"turns": []}', "KeyError: 'state'"),
        (
            '{"state": {"seats": [{"name": "Ada", "role": "captain"}]}}',
            "ValidationError",
        ),
    ],
)
def test_a_file_that_does_not_parse_is_named(tmp_path, text, problem):
    path = tmp_path / "broken.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(TranscriptError) as refused:
        load_transcript(path)
    assert str(refused.value).startswith(f"{path} cannot be read: {problem}")


def test_every_bad_file_is_named_in_one_error(tmp_path):
    empty = tmp_path / "empty.json"
    empty.write_text("", encoding="utf-8")
    recounted = edited(tmp_path, nobody_ejected)
    with pytest.raises(TranscriptError) as refused:
        load_games([empty, PILOT / "seed-2-agents.json", recounted])
    named = [line.split(" cannot be ")[0] for line in str(refused.value).splitlines()]
    assert named == [str(empty), str(recounted)]


@pytest.mark.parametrize("command", [review.truth, evaluate.main])
def test_the_commands_refuse_a_bad_transcript(command, tmp_path, monkeypatch, capsys):
    path = edited(tmp_path, nobody_ejected)
    with pytest.raises(SystemExit) as stopped:
        run(command, monkeypatch, capsys, PILOT / "seed-2-agents.json", path)
    assert str(stopped.value) == (
        f"{path} cannot be counted: "
        "meeting 1's votes send Bram ashore, but it records nobody."
    )
    assert capsys.readouterr().out == ""
