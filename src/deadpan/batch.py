"""`uv run batch`: play a list of seeds one after another, into one folder.

A seed that already has a transcript in the folder is skipped, so after a stop
the same command plays only what is left. With --agents the batch ends at the
first failed call or the spend cap rather than going on to the next seed.
Under a fault that comes and goes, going on could leave a string of games cut
off part way, and saved() counts each of those as done for good.
"""

import argparse
import re
import shlex
from collections import Counter
from pathlib import Path

from deadpan.game.board import load_board
from deadpan.game.state import GameConfig
from deadpan.llm.adapter import AzureProvider
from deadpan.llm.budget import Spend, SpendLedger
from deadpan.main import (
    AgentGame,
    explain_failure,
    play_agent_game,
    play_scripted_game,
)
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


def default_out(agents: bool) -> Path:
    """Where a batch saves when --out is not given. A scripted rehearsal goes
    to rehearsal/, which git and the image build both ignore, so its games
    never sit among the recorded LLM games under transcripts/."""
    return Path("transcripts") / "batch" if agents else Path("rehearsal")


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


def saved(folder: Path, seed: int, players: str) -> list[Path]:
    """Every transcript of `seed` by `players` in `folder`. save_transcript
    names the first seed-7-agents.json and any later one seed-7-agents-2.json,
    -3 and so on.

    Only the names are read. A game that stopped part way counts as saved too,
    because its calls were paid for, and playing the seed again would leave
    two different games under one seed.
    """
    name = re.compile(rf"seed-{seed}-{players}(?:-\d+)?\.json")
    found = folder.glob(f"seed-{seed}-{players}*.json")
    return sorted(path for path in found if name.fullmatch(path.name))


def read_commands(out: Path, players: str) -> list[str]:
    # One kind of player only. A folder can hold both kinds, such as games
    # kickoff saved with gpt-5-mini beside a scripted batch.
    files = f"{shlex.quote(str(out))}/seed-*-{players}*.json"
    return [f"uv run {command} {files}" for command in ("truth", "evaluate")]


def spend_since(ledger: SpendLedger, before: Spend) -> Spend:
    now = ledger.project_total()
    prompt = now.prompt_tokens - before.prompt_tokens
    completion = now.completion_tokens - before.completion_tokens
    return Spend(
        now.calls - before.calls, prompt, completion, ledger.cost(prompt, completion)
    )


def report_stop(seeds: list[int], game: AgentGame, out: Path) -> None:
    seed = game.state.seed
    if game.transcript is None:
        print(f"Seed {seed} stopped with nothing saved.")
    else:
        print(
            f"Seed {seed} stopped part way and is kept as {game.transcript.name}, "
            "which a re-run skips."
        )
    after = seeds[seeds.index(seed) + 1 :]
    if after:
        print(f"Not reached: {runs(after)}.")
    left = [s for s in seeds if not saved(out, s, "agents")]
    if left:
        print(
            f"Start again from seed {left[0]}: run the same command, and it skips "
            "every seed already saved."
        )
    else:
        print("Every seed has a transcript now, so nothing is left to play.")


def play_batch(seeds: list[int], out: Path, provider: AzureProvider | None) -> bool:
    """Plays each seed with no transcript in `out` yet, with scripted players
    when there is no provider. False when a failed call or the cap stopped it."""
    players = "scripted" if provider is None else "agents"
    # Only the batch shuffles. kickoff keeps the listed order, so `kickoff
    # --seed 7` deals and seats the pilot's seed 7 as it was, and the server's
    # live games are shown on the page, not counted.
    config = GameConfig(shuffle_names=True)
    board = load_board(config.map_path)
    before = None if provider is None else provider.ledger.project_total()
    finished, skipped = [], []
    stopped: AgentGame | None = None
    for count, seed in enumerate(seeds, start=1):
        place = f"Seed {seed}, {count} of {len(seeds)}"
        already = saved(out, seed, players)
        if already:
            names = ", ".join(path.name for path in already)
            print(f"{place}: skipped, the folder holds {names}.")
            skipped.append(seed)
            continue
        print(f"{place}.")
        walkers = {name: ScriptedPlayer(name, seed, board) for name in config.names}
        if provider is None:
            play_scripted_game(seed, board, walkers, out, config=config)
        else:
            game = play_agent_game(seed, board, walkers, provider, out, config=config)
            if game.failure is not None:
                stopped = game
                break
        finished.append(seed)

    print()
    if stopped is not None:
        print(explain_failure(stopped.failure, provider.settings) + "\n")
    print(f"Finished: {runs(finished) or 'none'}.")
    if skipped:
        print(f"Skipped, already saved: {runs(skipped)}.")
    if stopped is not None:
        report_stop(seeds, stopped, out)
    if provider is None:
        print("Scripted players call nothing, so there is no spend to report.")
    else:
        print(f"This batch, from the ledger: {spend_since(provider.ledger, before)}.")
        if not provider.ledger.priced:
            print(
                "It has no USD figure, as LLM_PRICE_INPUT_PER_M and "
                "LLM_PRICE_OUTPUT_PER_M are not set."
            )
    # With no file to match, zsh refuses the pattern and bash hands it to
    # evaluate unexpanded, so either way the commands would fail.
    if any(out.glob(f"seed-*-{players}*.json")):
        print(f"Read the games in {out} with:")
        for command in read_commands(out, players):
            print(f"  {command}")
    return stopped is None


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
        help=(
            "The folder the transcripts go in. Default: transcripts/batch with "
            "--agents, otherwise rehearsal/."
        ),
    )
    parser.add_argument(
        "--agents",
        action="store_true",
        help=(
            "LLM players speak and vote in meetings. This calls Azure OpenAI and "
            "costs money. Without it the players are scripted and nothing is called."
        ),
    )
    args = parser.parse_args()
    try:
        seeds = parse_seeds(args.seeds)
    except ValueError as error:
        parser.error(str(error))
    provider = None
    if args.agents:
        try:
            provider = AzureProvider()
        except RuntimeError as missing:
            raise SystemExit(str(missing)) from None
    if not play_batch(seeds, args.out or default_out(args.agents), provider):
        raise SystemExit(1)
