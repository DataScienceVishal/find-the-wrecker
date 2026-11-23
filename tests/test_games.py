import json
import logging
import random
import shutil
import threading
from itertools import pairwise
from pathlib import Path

import pytest
from helpers import ISLAND
from stand_in import FakeAzure, plays_safe, refused

from deadpan.game.state import GameConfig
from deadpan.game.turns import SILENT
from deadpan.llm.adapter import LedgerUnwritable
from deadpan.llm.budget import BudgetExceeded, SpendLedger
from deadpan.main import play_scripted_game
from deadpan.players.recorded import replays_exactly
from deadpan.players.scripted import ScriptedPlayer
from deadpan.server.games import (
    COOL_DOWN_SECONDS,
    COOLING_DOWN,
    COOLING_DOWN_NOTICE,
    NO_AZURE,
    NO_LEDGER,
    NO_LEDGER_FILE,
    NO_RECORDINGS_NOTICE,
    PAUSED_NOTICE,
    SPENT_NOTICE,
    UNWRITABLE,
    USED_UP_NOTICE,
    GameStopped,
    Programme,
    ReplayPool,
)
from deadpan.server.guards import CoolDown, DailyBook

REPO = Path(__file__).parent.parent
PILOT = REPO / "transcripts" / "pilot"


def priced(path, ceiling=20.0, **kwargs):
    return SpendLedger(
        path=path,
        price_input_per_m=0.25,
        price_output_per_m=2.0,
        project_ceiling_usd=ceiling,
        **kwargs,
    )


def programme(tmp_path, clock=None, **changes):
    ledger = changes.pop("ledger", None) or priced(tmp_path / "spend.json")
    waits = {"clock": clock} if clock else {}
    settings = {
        "players": "agents",
        "live_enabled": True,
        "board": ISLAND,
        "book": DailyBook(tmp_path / "today.json", games_per_day=10, streaming_hours=3),
        "pool": ReplayPool([PILOT], ISLAND, random.Random(1)),
        "provider": FakeAzure(plays_safe, ledger),
        "ledger": ledger,
        "persistent": True,
        "transcripts": tmp_path / "transcripts",
        "rng": random.Random(1),
        "cool_down": CoolDown(tmp_path / "cool-down.json", COOL_DOWN_SECONDS, **waits),
    }
    settings.update(changes)
    return Programme(**settings)


def blocked_by(tmp_path, guard):
    if guard == "switched off":
        return programme(tmp_path, live_enabled=False)
    if guard == "used up":
        book = DailyBook(tmp_path / "today.json", games_per_day=0, streaming_hours=3)
        return programme(tmp_path, book=book)
    if guard == "no Azure":
        return programme(tmp_path, provider=None)
    if guard == "no prices":
        return programme(tmp_path, ledger=SpendLedger(path=tmp_path / "spend.json"))
    if guard == "no share":
        return programme(tmp_path, persistent=False)
    if guard == "spent":
        return programme(tmp_path, ledger=priced(tmp_path / "spend.json", ceiling=0.0))
    raise ValueError(f"no such guard: {guard}")


def test_a_live_game_is_played_when_every_guard_allows_it(tmp_path):
    chosen = programme(tmp_path)
    game = chosen.next_game()
    assert (game.mode, game.played_by, game.calls_llm, game.notice) == (
        "live",
        "gpt-5-mini",
        True,
        None,
    )
    recordings_before = len(chosen.pool)
    assert game.play(SILENT).winner is not None
    assert len(list((tmp_path / "transcripts").glob("*.json"))) == 1
    assert len(chosen.pool) == recordings_before + 1
    assert chosen.book.games_left() == 9


@pytest.mark.parametrize(
    ("guard", "notice"),
    [
        ("switched off", PAUSED_NOTICE),
        ("used up", USED_UP_NOTICE),
        ("no Azure", PAUSED_NOTICE),
        ("no prices", PAUSED_NOTICE),
        ("no share", PAUSED_NOTICE),
        ("spent", SPENT_NOTICE),
    ],
)
def test_each_guard_turns_a_live_game_into_a_recorded_one(tmp_path, guard, notice):
    chosen = blocked_by(tmp_path, guard)
    assert chosen.blocked() is not None
    game = chosen.next_game()
    assert (game.mode, game.played_by, game.calls_llm, game.notice) == (
        "replay",
        "gpt-5-mini",
        False,
        notice,
    )
    assert game.play(SILENT).winner is not None


def test_scripted_games_skip_the_spend_guards(tmp_path):
    chosen = programme(
        tmp_path,
        players="scripted",
        provider=None,
        persistent=False,
        ledger=SpendLedger(path=tmp_path / "spend.json"),
    )
    game = chosen.next_game()
    assert (game.mode, game.played_by, game.calls_llm) == ("live", "scripted", False)
    assert game.play(SILENT).winner is not None
    assert chosen.book.games_left() == 10


def test_with_no_recordings_a_blocked_server_plays_scripted_with_a_notice(tmp_path):
    chosen = programme(
        tmp_path, live_enabled=False, pool=ReplayPool([], ISLAND, random.Random(1))
    )
    game = chosen.next_game()
    assert (game.mode, game.played_by, game.notice) == (
        "live",
        "scripted",
        NO_RECORDINGS_NOTICE,
    )


@pytest.mark.parametrize(
    ("answer", "text", "afterwards"),
    [
        (refused, "a call to Azure failed", COOLING_DOWN),
        (
            lambda messages: BudgetExceeded("deadpan has spent $20.00"),
            "used their budget",
            # A budget stop is the SPENT guard's to catch. This stand-in raises
            # without booking anything, so here that guard has nothing to refuse.
            None,
        ),
        (
            # The ledger read fine but could not be written. The adapter refuses
            # every later call, so a live game started after this would stop at
            # its first ask and only use up one of the day's games.
            lambda messages: LedgerUnwritable("the spend ledger could not book it"),
            "could not be written",
            UNWRITABLE,
        ),
    ],
)
def test_a_live_game_that_fails_stops_with_a_reason(tmp_path, answer, text, afterwards):
    ledger = priced(tmp_path / "spend.json")
    chosen = programme(tmp_path, provider=FakeAzure(answer, ledger), ledger=ledger)
    with pytest.raises(GameStopped, match=text):
        chosen.next_game().play(SILENT)
    assert chosen.blocked() == afterwards


def failing_azure(tmp_path, clock):
    ledger = priced(tmp_path / "spend.json")
    return programme(
        tmp_path, provider=FakeAzure(refused, ledger), ledger=ledger, clock=clock
    )


def test_recorded_games_play_through_the_cool_down_after_an_azure_failure(tmp_path):
    now = 0.0
    chosen = failing_azure(tmp_path, lambda: now)
    with pytest.raises(GameStopped):
        chosen.next_game().play(SILENT)
    game = chosen.next_game()
    assert (game.mode, game.notice) == ("replay", COOLING_DOWN_NOTICE)
    assert chosen.book.games_left() == 9
    now += COOL_DOWN_SECONDS - 1
    assert chosen.blocked() == COOLING_DOWN
    now += 1
    assert chosen.blocked() is None
    assert chosen.next_game().mode == "live"


def test_another_azure_failure_starts_the_cool_down_again(tmp_path):
    now = 0.0
    chosen = failing_azure(tmp_path, lambda: now)
    with pytest.raises(GameStopped):
        chosen.next_game().play(SILENT)
    now += COOL_DOWN_SECONDS
    with pytest.raises(GameStopped):
        chosen.next_game().play(SILENT)
    now += COOL_DOWN_SECONDS - 1
    assert chosen.blocked() == COOLING_DOWN
    assert chosen.book.games_left() == 8


def test_any_failure_in_a_live_game_starts_the_cool_down(tmp_path):
    def breaks(messages):
        return RuntimeError("a failure that is not a ProviderError")

    ledger = priced(tmp_path / "spend.json")
    chosen = programme(tmp_path, provider=FakeAzure(breaks, ledger), ledger=ledger)
    with pytest.raises(RuntimeError):
        chosen.next_game().play(SILENT)
    assert chosen.blocked() == COOLING_DOWN


def test_a_restart_on_the_same_share_keeps_the_cool_down(tmp_path):
    now = 1_000_000.0
    first = failing_azure(tmp_path, lambda: now)
    with pytest.raises(GameStopped):
        first.next_game().play(SILENT)
    # Scaled to zero, then started again by the next visitor, on the same share.
    now += 300
    again = programme(tmp_path, clock=lambda: now)
    assert again.blocked() == COOLING_DOWN
    now += COOL_DOWN_SECONDS - 300
    assert again.blocked() is None


class LeavesAtFirstTick:
    """An observer whose game is stopped as nobody is watching, as the
    broadcast stops an unwatched live game."""

    def __getattr__(self, name):
        return lambda *args: None

    def tick(self, state):
        raise GameStopped("The live game stopped early: nobody was watching.")


def test_a_live_game_stopped_on_purpose_starts_no_cool_down(tmp_path):
    chosen = programme(tmp_path)
    with pytest.raises(GameStopped):
        chosen.next_game().play(LeavesAtFirstTick())
    assert chosen.blocked() is None


def test_the_pool_keeps_only_finished_games_that_replay_exactly(tmp_path):
    share = tmp_path / "share"
    share.mkdir()
    shutil.copy(PILOT / "seed-1-agents.json", share / "kept.json")
    unfinished = json.loads((PILOT / "seed-2-agents.json").read_text(encoding="utf-8"))
    unfinished["state"]["winner"] = None
    (share / "unfinished.json").write_text(json.dumps(unfinished), encoding="utf-8")
    cut_short = (PILOT / "seed-3-agents.json").read_text(encoding="utf-8")[:500]
    (share / "cut-short.json").write_text(cut_short, encoding="utf-8")
    pool = ReplayPool([share, tmp_path / "missing"], ISLAND, random.Random(1))
    assert len(pool) == 1
    assert pool.add(share / "cut-short.json") is False


def a_scripted_transcript(folder):
    """Saves a game played by scripted players, as `uv run batch` and
    `kickoff --save` do, and returns its path."""
    walkers = {name: ScriptedPlayer(name, 7, ISLAND) for name in GameConfig().names}
    play_scripted_game(7, ISLAND, walkers, folder)
    [path] = folder.glob("*.json")
    return path


def test_the_pool_leaves_out_games_scripted_players_played(tmp_path, caplog):
    share = tmp_path / "share"
    share.mkdir()
    shutil.copy(PILOT / "seed-1-agents.json", share / "kept.json")
    scripted = a_scripted_transcript(share / "batch")
    with caplog.at_level(logging.INFO, logger="deadpan.server.games"):
        pool = ReplayPool([share], ISLAND, random.Random(1))
    assert [r.path.name for r in pool.recordings] == ["kept.json"]
    assert pool.add(scripted) is False
    assert "scripted players" in caplog.text


def test_games_on_the_share_are_checked_after_the_start(tmp_path, monkeypatch):
    # Each saved game is read and played again before it may be shown. On the
    # share that is done in a thread, so the server does not wait for it.
    share = tmp_path / "share"
    share.mkdir()
    for seed in (1, 2):
        shutil.copy(PILOT / f"seed-{seed}-agents.json", share / f"seed-{seed}.json")
    checking, done = threading.Event(), threading.Event()
    replays = replays_exactly

    def slow_on_the_share(state, board):
        if not done.is_set():
            checking.set()
            assert done.wait(10)
        return replays(state, board)

    pool = ReplayPool([PILOT], ISLAND, random.Random(1))
    monkeypatch.setattr("deadpan.server.games.replays_exactly", slow_on_the_share)
    checker = pool.add_later(share)
    assert checking.wait(10)
    assert len(pool) == 11
    assert all(pool.pick()[0].path.parent == PILOT for _ in range(5))
    done.set()
    checker.join(10)
    assert len(pool) == 13


def test_a_game_added_twice_is_one_recording(tmp_path):
    pool = ReplayPool([], ISLAND, random.Random(1))
    assert pool.add(PILOT / "seed-1-agents.json") is True
    assert pool.add(PILOT / "seed-1-agents.json") is False
    assert len(pool) == 1


def test_the_pool_never_shows_the_same_game_twice_running():
    pool = ReplayPool([PILOT], ISLAND, random.Random(1))
    picks = [pool.pick()[0].path for _ in range(50)]
    assert all(a != b for a, b in pairwise(picks))


def test_the_image_carries_every_pilot_game():
    assert len(ReplayPool([REPO / "transcripts"], ISLAND, random.Random(1))) >= 11


def test_an_unreadable_ledger_means_recorded_games_not_a_crash(tmp_path):
    (tmp_path / "spend.json").write_text("{", encoding="utf-8")
    chosen = programme(tmp_path)
    assert chosen.blocked() == NO_LEDGER
    assert chosen.outlook() == ("replay", 10)
    game = chosen.next_game()
    assert (game.mode, game.notice) == ("replay", PAUSED_NOTICE)


def test_a_missing_ledger_keeps_live_games_off_and_says_how_to_make_one(tmp_path):
    ledger = priced(tmp_path / "spend.json", missing_ok=False)
    chosen = programme(tmp_path, ledger=ledger)
    assert chosen.blocked() == NO_LEDGER_FILE
    assert "serve --create-ledger" in NO_LEDGER_FILE
    game = chosen.next_game()
    assert (game.mode, game.notice) == ("replay", PAUSED_NOTICE)
    assert chosen.book.games_left() == 10
    ledger.create()
    assert chosen.blocked() is None


def test_a_ledger_that_parses_but_lacks_its_counts_means_recorded_games(tmp_path):
    (tmp_path / "spend.json").write_text(
        json.dumps({"total": {}, "projects": {}}), encoding="utf-8"
    )
    chosen = programme(tmp_path)
    assert chosen.blocked() == NO_LEDGER
    assert chosen.next_calls_llm() is False
    game = chosen.next_game()
    assert (game.mode, game.notice) == ("replay", PAUSED_NOTICE)


def test_the_azure_settings_come_before_the_daily_count(tmp_path):
    book = DailyBook(tmp_path / "today.json", games_per_day=0, streaming_hours=3)
    assert programme(tmp_path, book=book, provider=None).blocked() == NO_AZURE


def test_the_pool_reads_each_game_from_disk_and_drops_one_that_has_gone(tmp_path):
    share = tmp_path / "share"
    share.mkdir()
    for seed in (1, 2):
        shutil.copy(PILOT / f"seed-{seed}-agents.json", share / f"seed-{seed}.json")
    pool = ReplayPool([share], ISLAND, random.Random(1))
    (share / "seed-1.json").unlink()
    assert {pool.pick()[0].path.name for _ in range(5)} == {"seed-2.json"}
    assert len(pool) == 1


def test_a_file_that_breaks_in_an_unforeseen_way_is_skipped(monkeypatch):
    def breaks(state, board):
        raise AttributeError("something nobody planned for")

    monkeypatch.setattr("deadpan.server.games.replays_exactly", breaks)
    assert len(ReplayPool([PILOT], ISLAND, random.Random(1))) == 0
