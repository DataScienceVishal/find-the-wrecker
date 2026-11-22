import json
from pathlib import Path

from helpers import ISLAND, NAMES, make_state

from deadpan.game.state import GameConfig
from deadpan.game.transcript import FORMAT, TurnRecorder, save_transcript
from deadpan.game.turns import play_game
from deadpan.game.views import View, render
from deadpan.players.scripted import ScriptedPlayer


def recorded_game(seed=7):
    recorder = TurnRecorder()
    players = recorder.wrap(
        {name: ScriptedPlayer(name, seed, ISLAND) for name in NAMES}
    )
    return play_game(seed, GameConfig(), ISLAND, players), recorder.turns


def test_only_meeting_turns_are_kept():
    state, turns = recorded_game()
    assert state.meetings
    assert {turn["phase"] for turn in turns} == {"speak", "vote"}
    statements = sum(len(m.statements) for m in state.meetings)
    votes = sum(len(m.votes) for m in state.meetings)
    assert len(turns) == statements + votes


def test_each_turn_holds_the_view_and_the_prompt_it_renders_to():
    _, turns = recorded_game()
    for turn in turns:
        view = View.model_validate(turn["view"])
        assert view.seat == turn["seat"]
        assert render(view) == turn["prompt"]


def test_the_recorded_votes_are_the_votes_that_counted():
    state, turns = recorded_game()
    recorded = [
        (turn["seat"], turn["reply"]["vote"])
        for turn in turns
        if turn["phase"] == "vote"
    ]
    counted = [(v.seat, v.choice) for m in state.meetings for v in m.votes]
    assert recorded == counted


def test_a_saved_transcript_holds_the_turns_and_is_never_overwritten(tmp_path):
    state, turns = recorded_game()
    first = save_transcript(state, tmp_path, "scripted", {"finished": True}, turns)
    second = save_transcript(state, tmp_path, "scripted", {"finished": True}, turns)
    assert first.name == "seed-7-scripted.json"
    assert second.name == "seed-7-scripted-2.json"
    record = json.loads(first.read_text())
    assert record["format"] == FORMAT
    assert len(record["turns"]) == len(turns)
    assert record["state"]["seed"] == 7


def test_a_save_keeps_the_earlier_file_when_another_appears_after_the_check(
    tmp_path, monkeypatch
):
    first = save_transcript(make_state(), tmp_path, "scripted")
    before = first.read_text(encoding="utf-8")
    # As if another save created the file between looking for the name and
    # writing to it.
    monkeypatch.setattr(Path, "exists", lambda self: False)
    second = save_transcript(make_state(), tmp_path, "scripted")
    assert second != first
    assert first.read_text(encoding="utf-8") == before


def test_the_commit_comes_from_the_environment_when_set(tmp_path, monkeypatch):
    monkeypatch.setenv("DEADPAN_COMMIT", "abc1234")
    path = save_transcript(make_state(), tmp_path, "scripted")
    assert json.loads(path.read_text(encoding="utf-8"))["commit"] == "abc1234"
