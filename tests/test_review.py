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
FIRST_LIVE_GAME = PILOT / "seed-7-agents.json"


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
    record, state = load_transcript(FIRST_LIVE_GAME)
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
    record, _ = load_transcript(FIRST_LIVE_GAME)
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


@pytest.mark.parametrize(
    ("change", "problem"),
    [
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
    ],
)
def test_a_transcript_that_does_not_add_up_is_refused(tmp_path, change, problem):
    path = edited(tmp_path, change)
    with pytest.raises(TranscriptError) as refused:
        load_transcript(path)
    message = str(refused.value)
    assert message.startswith(f"{path} cannot be counted: ")
    assert problem in message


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
