from pathlib import Path

from helpers import ISLAND, NAMES

from deadpan.game.state import GameConfig
from deadpan.game.turns import play_game
from deadpan.players.recorded import play_again, replays_exactly
from deadpan.players.scripted import ScriptedPlayer
from deadpan.review import load_transcript

TRANSCRIPTS = Path(__file__).parent.parent / "transcripts"


class Mute:
    """Walks as its scripted player does, but every statement and vote is unusable."""

    def __init__(self, walker):
        self.walker = walker

    def take_turn(self, view):
        if view.phase == "act":
            return self.walker.take_turn(view)
        return "no reply"


def test_every_finished_llm_game_under_transcripts_replays_exactly():
    # The server replays these, and drops one that no longer replays with a
    # single log line. A replay deals again, so once the batch is saved here a
    # change to seat_order that moves its seats fails this test instead.
    paths = sorted(TRANSCRIPTS.rglob("*-agents*.json"))
    assert sum(path.parent.name == "pilot" for path in paths) == 11
    records = [load_transcript(path)[1] for path in paths]
    assert all(replays_exactly(record, ISLAND) for record in records if record.winner)


def test_a_game_with_shuffled_names_replays_exactly():
    # The server replays every finished LLM game under transcripts/, the
    # batch's included, so a replay has to seat the names as the game did.
    players = {name: ScriptedPlayer(name, 101, ISLAND) for name in NAMES}
    record = play_game(101, GameConfig(shuffle_names=True), ISLAND, players)
    assert [seat.name for seat in record.seats] != NAMES
    assert replays_exactly(record, ISLAND)


def test_a_statement_and_a_vote_that_fell_back_fall_back_again():
    players = {name: ScriptedPlayer(name, 7, ISLAND) for name in NAMES}
    players["Dev"] = Mute(players["Dev"])
    record = play_game(7, GameConfig(), ISLAND, players)
    assert any(s.fallback for m in record.meetings for s in m.statements)
    assert any(v.fallback for m in record.meetings for v in m.votes)
    again = play_again(record, ISLAND)
    assert again.model_dump(exclude={"violations"}) == record.model_dump(
        exclude={"violations"}
    )


def test_a_record_that_drifted_or_never_finished_is_not_replayed():
    _, record = load_transcript(TRANSCRIPTS / "pilot" / "seed-1-agents.json")
    drifted = record.model_copy(deep=True)
    # The first recorded move becomes a wait, so the trail no longer fits the sightings.
    entry = next(e for e in drifted.trail if e.action == "move")
    entry.action, entry.target = "wait", ""
    assert not replays_exactly(drifted, ISLAND)
    assert not replays_exactly(record.model_copy(update={"winner": None}), ISLAND)
