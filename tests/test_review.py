import json
from pathlib import Path

from helpers import ISLAND, NAMES

from deadpan.game.state import GameConfig
from deadpan.game.table import render_game
from deadpan.game.transcript import TurnRecorder, save_transcript
from deadpan.game.turns import play_game
from deadpan.players.scripted import ScriptedPlayer
from deadpan.review import load_transcript, replay_text

FIRST_LIVE_GAME = (
    Path(__file__).parent.parent / "transcripts" / "pilot" / "seed-7-agents.json"
)


def saved_scripted_game(folder):
    recorder = TurnRecorder()
    players = recorder.wrap({name: ScriptedPlayer(name, 7, ISLAND) for name in NAMES})
    state = play_game(7, GameConfig(), ISLAND, players)
    path = save_transcript(
        state, folder, "scripted", {"finished": True}, recorder.turns
    )
    return state, path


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
