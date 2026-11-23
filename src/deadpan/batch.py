"""`uv run batch`: play a list of seeds one after another, into one folder."""

import argparse
import re
import shlex
from collections import Counter
from pathlib import Path

from deadpan.game.board import load_board
from deadpan.game.state import GameConfig
from deadpan.main import play_scripted_game
from deadpan.players.scripted import ScriptedPlayer

FORMS = "Give them as 101-160, or as 101,104,110-112."


def parse_seeds(text: str) -> list[int]:
    """The seeds `text` names, in its order. Anything else is a ValueError
    whose message says what is wrong, for the command line to show."""
    if not text.strip():
        raise ValueError(f"--seeds names no seed. {FORMS}")
    seeds = []
    for part in (piece.strip() for piece in text.split(",")):
        bounds = re.fullmatch(r"(\d+)(?:-(\d+))?", part, flags=re.ASCII)
        if bounds is None:
            raise ValueError(f"{part!r} is not a seed or a range of seeds. {FORMS}")
        first = int(bounds[1])
        last = first if bounds[2] is None else int(bounds[2])
        if last < first:
            raise ValueError(f"{part} counts down. Write the range as {last}-{first}.")
        seeds.extend(range(first, last + 1))
    repeated = [seed for seed, times in Counter(seeds).items() if times > 1]
    if repeated:
        raise ValueError(f"Seed {repeated[0]} is named more than once.")
    return seeds


def runs(seeds: list[int]) -> str:
    """Seeds written the way --seeds takes them, each unbroken run as a range."""
    stretches: list[list[int]] = []
    for seed in seeds:
        if stretches and seed == stretches[-1][-1] + 1:
            stretches[-1].append(seed)
        else:
            stretches.append([seed])
    return ",".join(
        f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]) for run in stretches
    )


def read_commands(out: Path, players: str) -> list[str]:
    # One kind of player only. A folder can hold both kinds, such as games
    # kickoff saved with gpt-5-mini beside a scripted batch.
    files = f"{shlex.quote(str(out))}/seed-*-{players}*.json"
    return [f"uv run {command} {files}" for command in ("truth", "evaluate")]


def play_batch(seeds: list[int], out: Path) -> None:
    config = GameConfig()
    board = load_board(config.map_path)
    for count, seed in enumerate(seeds, start=1):
        print(f"Seed {seed}, {count} of {len(seeds)}.")
        walkers = {name: ScriptedPlayer(name, seed, board) for name in config.names}
        play_scripted_game(seed, board, walkers, out)
    print(f"\nFinished: {runs(seeds)}.")
    print(f"Read the games in {out} with:")
    for command in read_commands(out, "scripted"):
        print(f"  {command}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Play a list of seeds one after another and save every game."
    )
    parser.add_argument(
        "--seeds", required=True, help="Such as 101-160, or 101,104,110-112."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("transcripts") / "batch",
        help="The folder the transcripts go in. Default: transcripts/batch.",
    )
    args = parser.parse_args()
    try:
        seeds = parse_seeds(args.seeds)
    except ValueError as error:
        parser.error(str(error))
    play_batch(seeds, args.out)
