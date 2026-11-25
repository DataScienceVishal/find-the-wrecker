"""`uv run batch` with scripted players, and with the stand-in wherever Azure
would answer."""

import glob
import json
import shlex
import shutil
from pathlib import Path

import pytest
from helpers import NAMES
from stand_in import FakeAzure, plays_safe, refused

from deadpan import evaluate
from deadpan.batch import default_out, main, parse_seeds, runs, saved
from deadpan.game.rules import seat_order
from deadpan.llm.adapter import LedgerUnwritable, ProviderError
from deadpan.llm.budget import BudgetExceeded, Spend, SpendLedger
from deadpan.review import load_games


def batch(monkeypatch, *argv):
    monkeypatch.setattr("sys.argv", ["batch", *argv])
    main()


def printed_commands(printed):
    """The commands the batch printed for reading its folder, split as a shell
    would split them, with each file pattern expanded as a shell would."""
    commands = {}
    for line in printed.splitlines():
        if line.startswith("  uv run "):
            _, _, name, pattern = shlex.split(line)
            commands[name] = sorted(glob.glob(pattern))
    return commands


@pytest.mark.parametrize(
    ("text", "seeds"),
    [
        ("101-160", list(range(101, 161))),
        ("101,104,110-112", [101, 104, 110, 111, 112]),
        ("7", [7]),
        ("0", [0]),
        (" 12 , 3-4 ", [12, 3, 4]),
    ],
)
def test_seeds_are_read_in_the_order_given(text, seeds):
    assert parse_seeds(text) == seeds


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "--seeds names no seed. Give them as 101-160, or as 101,104,110-112."),
        (" ", "--seeds names no seed."),
        ("abc", "'abc' is not a seed or a range of seeds. Give them as 101-160"),
        ("101,,104", "'' is not a seed or a range of seeds."),
        ("101,", "'' is not a seed or a range of seeds."),
        ("1.5", "'1.5' is not a seed"),
        ("-5", "'-5' is not a seed"),
        ("101-", "'101-' is not a seed"),
        ("101-110-120", "'101-110-120' is not a seed"),
        ("160-101", "160-101 counts down. Write the range as 101-160."),
        ("101-105,103", "Seed 103 is named more than once."),
    ],
)
def test_seeds_that_cannot_be_read_are_refused(text, problem):
    with pytest.raises(ValueError) as caught:
        parse_seeds(text)
    assert problem in str(caught.value)


@pytest.mark.parametrize(
    ("seeds", "text"),
    [
        ([101], "101"),
        ([101, 102, 103], "101-103"),
        ([101, 104, 110, 111, 112], "101,104,110-112"),
        ([7, 3, 4], "7,3-4"),
    ],
)
def test_a_list_of_seeds_is_printed_the_way_seeds_takes_it(seeds, text):
    assert runs(seeds) == text
    assert parse_seeds(text) == seeds


def test_the_command_refuses_bad_seeds_before_playing(tmp_path, monkeypatch, capsys):
    out = tmp_path / "batch"
    with pytest.raises(SystemExit) as stopped:
        batch(monkeypatch, "--seeds", "160-101", "--out", str(out))
    assert stopped.value.code == 2
    assert "error: 160-101 counts down." in capsys.readouterr().err
    assert not out.exists()


def test_a_scripted_batch_saves_games_the_read_commands_accept(
    tmp_path, monkeypatch, capsys
):
    out = tmp_path / "batch"
    batch(monkeypatch, "--seeds", "101-103", "--out", str(out))
    printed = capsys.readouterr().out
    files = sorted(out.iterdir())
    assert [path.name for path in files] == [
        "seed-101-scripted.json",
        "seed-102-scripted.json",
        "seed-103-scripted.json",
    ]
    games, dropped = load_games(files)
    assert [record["players"] for _, record, _ in games] == ["scripted"] * 3
    assert [state.seed for _, _, state in games] == [101, 102, 103]
    assert dropped == []

    commands = printed_commands(printed)
    assert commands == {
        "truth": list(map(str, files)),
        "evaluate": list(map(str, files)),
    }
    monkeypatch.setattr("sys.argv", ["evaluate", *commands["evaluate"]])
    evaluate.main()
    printed = capsys.readouterr().out
    # Seated by its seed, 101 ends with the jobs done before any meeting.
    assert "Meetings re-voted: 2 from 2 of the 3 games;" in printed
    assert "No LLM played these games" in printed


def seat_orders(folder):
    """Each saved game's names in seat order, and whether it was dealt shuffled."""
    found = {}
    for path in sorted(folder.iterdir()):
        state = json.loads(path.read_text("utf-8"))["state"]
        seated = [seat["name"] for seat in state["seats"]]
        found[state["seed"]] = (seated, state["config"]["shuffle_names"])
    return found


def test_a_scripted_batch_seats_each_game_in_its_own_seeds_order(
    tmp_path, monkeypatch
):
    out = tmp_path / "batch"
    batch(monkeypatch, "--seeds", "101-102", "--out", str(out))
    assert seat_orders(out) == {
        seed: (seat_order(NAMES, seed), True) for seed in (101, 102)
    }


def test_a_seed_is_saved_under_its_own_name_or_a_numbered_copy(tmp_path):
    for name in (
        "seed-1-agents.json",
        "seed-1-agents-3.json",
        "seed-1-agents-old.json",
        "seed-10-agents.json",
        "seed-1-scripted.json",
        "seed-2-agents-2.json",
        "notes.txt",
    ):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    names = [
        [path.name for path in saved(tmp_path, seed, "agents")] for seed in (1, 2, 3)
    ]
    assert names == [
        ["seed-1-agents-3.json", "seed-1-agents.json"],
        ["seed-2-agents-2.json"],
        [],
    ]
    assert saved(tmp_path / "not-made-yet", 1, "agents") == []


def test_a_second_scripted_batch_plays_only_the_seed_not_saved(
    tmp_path, monkeypatch, capsys
):
    out = tmp_path / "batch"
    batch(monkeypatch, "--seeds", "101-103", "--out", str(out))
    # A numbered copy on its own still counts as the seed saved.
    shutil.move(out / "seed-102-scripted.json", out / "seed-102-scripted-2.json")
    capsys.readouterr()

    batch(monkeypatch, "--seeds", "101-104", "--out", str(out))
    printed = capsys.readouterr().out
    assert (
        "Seed 102, 2 of 4: skipped, the folder holds seed-102-scripted-2.json."
        in printed
    )
    assert "Seed 104, 4 of 4." in printed
    assert printed.count("Transcript: ") == 1
    assert "Finished: 104." in printed
    assert "Skipped, already saved: 101-103." in printed
    assert sorted(path.name for path in out.iterdir()) == [
        "seed-101-scripted.json",
        "seed-102-scripted-2.json",
        "seed-103-scripted.json",
        "seed-104-scripted.json",
    ]


class BookingAzure(FakeAzure):
    """Checks the ledger before each call and books the reply after it, as
    AzureProvider does, so a game that stops part way has paid calls."""

    def complete(self, messages, **kwargs):
        self.ledger.check()
        completion = super().complete(messages, **kwargs)
        self.ledger.record(completion.prompt_tokens, completion.completion_tokens)
        return completion


def azure_from_now_on(monkeypatch, provider):
    """The provider the batch gets when it builds AzureProvider()."""
    monkeypatch.setattr("deadpan.batch.AzureProvider", lambda: provider)
    return provider


def down_after(transcript, failure, replies=0):
    """Plays safe until `transcript` is saved and `replies` more replies have
    gone back, then answers every call with `failure`."""
    sent = 0

    def answer(messages):
        nonlocal sent
        if transcript.exists():
            if sent == replies:
                return failure
            sent += 1
        return plays_safe(messages)

    return answer


def llm_batch(monkeypatch, out, seeds="101-103"):
    batch(monkeypatch, "--seeds", seeds, "--out", str(out), "--agents")


# Seated by its seed, game 101 ends before any meeting, so it calls nothing.
# A test that needs its first seed to call starts at 102.
CALLING_SEEDS = "102-104"


def test_three_seeds_with_llm_players_write_three_transcripts(
    tmp_path, monkeypatch, capsys
):
    out = tmp_path / "batch"
    ledger = SpendLedger(path=tmp_path / "ledger.json")
    provider = azure_from_now_on(monkeypatch, BookingAzure(plays_safe, ledger))
    llm_batch(monkeypatch, out)
    saved_games = sorted(out.iterdir())
    assert [path.name for path in saved_games] == [
        "seed-101-agents.json",
        "seed-102-agents.json",
        "seed-103-agents.json",
    ]
    records = [json.loads(path.read_text("utf-8")) for path in saved_games]
    assert [record["state"]["seed"] for record in records] == [101, 102, 103]
    assert all(record["finished"] for record in records)
    assert sum(record["spend"]["calls"] for record in records) == len(
        provider.stand_in.requests
    )
    printed = capsys.readouterr().out
    assert "Finished: 101-103." in printed
    assert f"This batch, from the ledger: {ledger.project_total()}." in printed
    assert "LLM_PRICE_INPUT_PER_M and LLM_PRICE_OUTPUT_PER_M are not set" in printed


def test_llm_games_in_a_batch_are_seated_by_their_seeds_too(tmp_path, monkeypatch):
    out = tmp_path / "batch"
    ledger = SpendLedger(path=tmp_path / "ledger.json")
    azure_from_now_on(monkeypatch, BookingAzure(plays_safe, ledger))
    llm_batch(monkeypatch, out)
    assert seat_orders(out) == {
        seed: (seat_order(NAMES, seed), True) for seed in (101, 102, 103)
    }


def test_a_second_batch_skips_all_three_and_makes_no_call(
    tmp_path, monkeypatch, capsys
):
    out = tmp_path / "batch"
    ledger = SpendLedger(path=tmp_path / "ledger.json")
    azure_from_now_on(monkeypatch, BookingAzure(plays_safe, ledger))
    llm_batch(monkeypatch, out)
    capsys.readouterr()

    again = azure_from_now_on(monkeypatch, BookingAzure(plays_safe, ledger))
    llm_batch(monkeypatch, out)
    printed = capsys.readouterr().out
    assert again.stand_in.requests == []
    for count, seed in enumerate((101, 102, 103), start=1):
        assert (
            f"Seed {seed}, {count} of 3: skipped, the folder holds "
            f"seed-{seed}-agents.json." in printed
        )
    assert "Finished: none." in printed
    assert "This batch, from the ledger: 0 calls, 0 in / 0 out" in printed
    assert len(list(out.iterdir())) == 3


@pytest.mark.parametrize(
    "failure",
    [
        ProviderError("NotFoundError", status_code=404),
        BudgetExceeded("deadpan has spent $4.00 of its $4.00 ceiling."),
        LedgerUnwritable("The spend ledger could not be written."),
    ],
    ids=["provider-error", "budget-exceeded", "ledger-unwritable"],
)
def test_an_azure_failure_on_the_second_seed_stops_the_batch_there(
    failure, tmp_path, monkeypatch, capsys
):
    out = tmp_path / "batch"
    ledger = SpendLedger(path=tmp_path / "ledger.json")
    answer = down_after(out / "seed-101-agents.json", failure)
    azure_from_now_on(monkeypatch, BookingAzure(answer, ledger))
    with pytest.raises(SystemExit) as stopped:
        llm_batch(monkeypatch, out)
    assert stopped.value.code == 1
    assert [path.name for path in out.iterdir()] == ["seed-101-agents.json"]
    printed = capsys.readouterr().out
    assert "Seed 103, 3 of 3" not in printed
    assert "Finished: 101." in printed
    assert "Seed 102 stopped with nothing saved." in printed
    assert "Not reached: 103." in printed
    assert "Start again from seed 102" in printed

    azure_from_now_on(monkeypatch, BookingAzure(plays_safe, ledger))
    llm_batch(monkeypatch, out)
    printed = capsys.readouterr().out
    assert "Seed 101, 1 of 3: skipped" in printed
    assert "Seed 102, 2 of 3.\n" in printed
    assert "Finished: 102-103." in printed
    assert len(list(out.iterdir())) == 3


def test_a_game_cut_off_part_way_is_kept_and_the_rerun_starts_after_it(
    tmp_path, monkeypatch, capsys
):
    out = tmp_path / "batch"
    ledger = SpendLedger(
        path=tmp_path / "ledger.json", price_input_per_m=0.25, price_output_per_m=2.00
    )
    timeout = ProviderError("APITimeoutError")
    answer = down_after(out / "seed-101-agents.json", timeout, replies=3)
    azure_from_now_on(monkeypatch, BookingAzure(answer, ledger))
    with pytest.raises(SystemExit):
        llm_batch(monkeypatch, out)
    kept = json.loads((out / "seed-102-agents.json").read_text("utf-8"))
    assert (kept["finished"], kept["spend"]["calls"]) == (False, 3)
    printed = capsys.readouterr().out
    assert (
        "Seed 102 stopped part way and is kept as seed-102-agents.json, "
        "which a re-run skips." in printed
    )
    assert "Start again from seed 103" in printed
    assert f"This batch, from the ledger: {ledger.project_total()}." in printed
    assert "LLM_PRICE_INPUT_PER_M" not in printed

    azure_from_now_on(monkeypatch, BookingAzure(plays_safe, ledger))
    llm_batch(monkeypatch, out)
    printed = capsys.readouterr().out
    assert (
        "Seed 102, 2 of 3: skipped, the folder holds seed-102-agents.json." in printed
    )
    assert "Finished: 103." in printed


def test_a_last_seed_cut_off_part_way_leaves_nothing_to_start_from(
    tmp_path, monkeypatch, capsys
):
    out = tmp_path / "batch"
    ledger = SpendLedger(path=tmp_path / "ledger.json")
    timeout = ProviderError("APITimeoutError")
    answer = down_after(out / "seed-101-agents.json", timeout, replies=3)
    azure_from_now_on(monkeypatch, BookingAzure(answer, ledger))
    with pytest.raises(SystemExit):
        batch(monkeypatch, "--seeds", "101-102", "--out", str(out), "--agents")
    printed = capsys.readouterr().out
    assert "Not reached" not in printed
    assert "Every seed has a transcript now, so nothing is left to play." in printed


def test_a_batch_stopped_at_its_first_seed_offers_no_command_to_read(
    tmp_path, monkeypatch, capsys
):
    out = tmp_path / "batch"
    ledger = SpendLedger(path=tmp_path / "ledger.json")
    azure_from_now_on(monkeypatch, BookingAzure(refused, ledger))
    with pytest.raises(SystemExit):
        llm_batch(monkeypatch, out, CALLING_SEEDS)
    printed = capsys.readouterr().out
    assert "Finished: none." in printed
    assert "Start again from seed 102" in printed
    assert "uv run" not in printed


def test_llm_players_without_azure_settings_stop_before_any_game(tmp_path, monkeypatch):
    out = tmp_path / "batch"
    with pytest.raises(SystemExit) as stopped:
        llm_batch(monkeypatch, out)
    assert "Cannot call Azure: AZURE_OPENAI_ENDPOINT" in str(stopped.value.code)
    assert not out.exists()


def test_a_scripted_rehearsal_saves_outside_the_recorded_games_by_default():
    assert default_out(agents=False) == Path("rehearsal")
    assert default_out(agents=True) == Path("transcripts") / "batch"


def test_the_batch_reports_only_its_own_spend_from_a_ledger_that_holds_some(
    tmp_path, monkeypatch, capsys
):
    ledger = SpendLedger(
        path=tmp_path / "ledger.json", price_input_per_m=0.25, price_output_per_m=2.00
    )
    ledger.record(1_000_000, 1_000_000)
    before = ledger.project_total()
    azure_from_now_on(monkeypatch, BookingAzure(plays_safe, ledger))
    llm_batch(monkeypatch, tmp_path / "batch")
    after = ledger.project_total()
    prompt = after.prompt_tokens - before.prompt_tokens
    completion = after.completion_tokens - before.completion_tokens
    own = Spend(after.calls - before.calls, prompt, completion, ledger.cost(prompt, completion))
    printed = capsys.readouterr().out
    assert f"This batch, from the ledger: {own}." in printed
    assert f"This batch, from the ledger: {after}." not in printed


def test_a_ledger_already_at_its_cap_stops_the_batch_before_a_call(
    tmp_path, monkeypatch, capsys
):
    ledger = SpendLedger(
        path=tmp_path / "ledger.json",
        budget_usd=1.00,
        price_input_per_m=0.25,
        price_output_per_m=2.00,
    )
    ledger.record(5_000_000, 0)
    azure = BookingAzure(plays_safe, ledger)
    azure_from_now_on(monkeypatch, azure)
    with pytest.raises(SystemExit):
        llm_batch(monkeypatch, tmp_path / "batch", CALLING_SEEDS)
    printed = capsys.readouterr().out
    assert "Seed 102 stopped with nothing saved." in printed
    assert azure.stand_in.requests == []
