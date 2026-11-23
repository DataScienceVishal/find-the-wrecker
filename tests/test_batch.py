"""`uv run batch` with scripted players."""

import glob
import shlex
import shutil

import pytest

from deadpan import evaluate
from deadpan.batch import main, parse_seeds, saved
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
    with pytest.raises(ValueError) as refused:
        parse_seeds(text)
    assert problem in str(refused.value)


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
    saved = sorted(out.iterdir())
    assert [path.name for path in saved] == [
        "seed-101-scripted.json",
        "seed-102-scripted.json",
        "seed-103-scripted.json",
    ]
    games, dropped = load_games(saved)
    assert [record["players"] for _, record, _ in games] == ["scripted"] * 3
    assert [state.seed for _, _, state in games] == [101, 102, 103]
    assert dropped == []

    commands = printed_commands(printed)
    assert commands == {
        "truth": list(map(str, saved)),
        "evaluate": list(map(str, saved)),
    }
    monkeypatch.setattr("sys.argv", ["evaluate", *commands["evaluate"]])
    evaluate.main()
    assert "from 3 games" in capsys.readouterr().out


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
