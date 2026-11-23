"""`uv run batch` with scripted players."""

import glob
import shlex

import pytest

from deadpan import evaluate
from deadpan.batch import main, parse_seeds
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
