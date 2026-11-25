"""Plays one game of Deadpan through a CrewAI Flow.

The Flow only decides which step runs next. Every rule lives in deadpan.game,
so turns.play_game can play the same game without CrewAI, and
tests/test_game.py::test_the_flow_and_play_game_play_the_same_game checks
that the two agree.
"""

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from crewai.flow import Flow, listen, router, start

from deadpan.game.board import Board, load_board
from deadpan.game.rules import deal
from deadpan.game.state import GameConfig, GameState
from deadpan.game.table import render_game
from deadpan.game.transcript import TurnRecorder, save_transcript
from deadpan.game.turns import SILENT, Observer, play_until_meeting, run_meeting
from deadpan.llm.adapter import AzureProvider, ProviderError, Settings
from deadpan.llm.bridge import AdapterLLM
from deadpan.llm.budget import BudgetExceeded
from deadpan.players.agent import AgentPlayer
from deadpan.players.base import Player
from deadpan.players.scripted import ScriptedPlayer

# The fields deal() fills in. Everything else keeps its default, and the
# state's `id` belongs to the Flow, so the dealt state is copied field by field.
DEALT = ("seats", "wrecker", "jobs", "cover", "positions", "ready_at")


class DeadpanFlow(Flow[GameState]):
    def __init__(
        self,
        board: Board,
        players: dict[str, Player],
        observer: Observer = SILENT,
        **kwargs,
    ):
        super().__init__(**kwargs)
        # Kept off the state: the map, the players and whoever is watching
        # are not game data.
        self.board = board
        self.players = players
        self.observer = observer

    @start()
    def deal_roles(self):
        dealt = deal(self.state.seed, self.state.config, self.board)
        for field in DEALT:
            setattr(self.state, field, getattr(dealt, field))

    @router(deal_roles)
    def first_watch(self) -> Literal["play"]:
        return "play"

    @listen("play")
    def play_ticks(self):
        play_until_meeting(self.state, self.board, self.players, self.observer)

    @router(play_ticks)
    def after_ticks(self) -> Literal["meeting", "game_over"]:
        return "game_over" if self.state.winner else "meeting"

    @listen("meeting")
    def hold_meeting(self):
        run_meeting(self.state, self.board, self.players, self.observer)

    @router(hold_meeting)
    def after_meeting(self) -> Literal["play", "game_over"]:
        return "game_over" if self.state.winner else "play"

    @listen("game_over")
    def finish(self):
        print(render_game(self.state, self.board))


def kickoff():
    parser = argparse.ArgumentParser(description="Play one game of Deadpan.")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--agents",
        action="store_true",
        help="LLM agents speak and vote in meetings. This calls Azure OpenAI and costs money.",
    )
    parser.add_argument(
        "--save",
        action="store_true",
        help="Save a scripted game to transcripts/. Games with --agents are always saved.",
    )
    args = parser.parse_args()
    config = GameConfig()
    board = load_board(config.map_path)
    walkers = {name: ScriptedPlayer(name, args.seed, board) for name in config.names}
    if not args.agents:
        saving = Path("transcripts") if args.save else None
        play_scripted_game(args.seed, board, walkers, saving)
        return
    try:
        provider = AzureProvider()
    except RuntimeError as missing:
        raise SystemExit(str(missing)) from None
    play_with_agents(args.seed, board, walkers, provider, Path("transcripts"))


def flow_inputs(seed: int, config: GameConfig | None) -> dict:
    # The Flow validates its inputs into the state, so a config passed here is
    # the one deal_roles deals with and the transcript records.
    if config is None:
        return {"seed": seed}
    return {"seed": seed, "config": config.model_dump()}


def play_scripted_game(
    seed: int,
    board: Board,
    walkers: dict[str, Player],
    transcripts: Path | None,
    config: GameConfig | None = None,
) -> GameState:
    """A game with no LLM in it, saved to `transcripts` unless that is None."""
    recorder = TurnRecorder()
    players = walkers if transcripts is None else recorder.wrap(walkers)
    flow = DeadpanFlow(board=board, players=players, suppress_flow_events=True)
    flow.kickoff(inputs=flow_inputs(seed, config))
    if transcripts is not None:
        path = save_transcript(
            flow.state, transcripts, "scripted", {"finished": True}, recorder.turns
        )
        print(f"Transcript: {path}")
    return flow.state


# What a refused call usually means, by HTTP status, in the words a fix needs.
AZURE_HINTS = {
    400: (
        "Azure rejected the request itself. A newer AZURE_OPENAI_API_VERSION, or "
        "LLM_REASONING_EFFORT set to nothing, usually fixes it."
    ),
    401: "The key does not fit the endpoint. Check AZURE_OPENAI_API_KEY.",
    404: (
        "Azure has nothing at that address. AZURE_OPENAI_ENDPOINT should be "
        "https://<resource>.openai.azure.com, either alone or followed by /openai/v1/ "
        "for Azure's v1 API. LLM_MODEL must be the deployment's name in Azure, and "
        "without /openai/v1/ the API version must be one the resource supports."
    ),
    429: "Azure is limiting the rate of calls. Wait a minute, then run it again.",
}


def describe_endpoint(settings: Settings) -> str:
    """Where a call goes, without the resource's own name or the key."""
    parts = urlparse(settings.endpoint)
    domain = parts.netloc.split(".", 1)[-1]
    if settings.uses_v1_api:
        version = "Azure's v1 API, which needs no API version"
    else:
        version = f"API version {settings.api_version!r}"
    return (
        f"a host ending .{domain}, path {parts.path or '/'!r}, deployment "
        f"{settings.model!r}, {version}"
    )


def explain_failure(error: Exception, settings: Settings) -> str:
    if isinstance(error, BudgetExceeded):
        return f"The spending cap stopped the game. {error}"
    status = getattr(error, "status_code", None)
    # A ProviderError's text is the SDK's class name, such as APITimeoutError.
    answered = f"{status or 'nothing'} ({error})"
    lines = [
        f"The game stopped: Azure answered {answered}.",
        f"The call went to {describe_endpoint(settings)}.",
    ]
    if status in AZURE_HINTS:
        lines.append(AZURE_HINTS[status])
    return "\n".join(lines)


@dataclass
class AgentGame:
    """One game with LLM players: its end, where it was saved, and the failure
    that stopped it early, if one did."""

    state: GameState
    transcript: Path | None
    failure: Exception | None


def play_agent_game(
    seed: int,
    board: Board,
    walkers: dict[str, Player],
    provider: AzureProvider,
    transcripts: Path,
    observer: Observer = SILENT,
    config: GameConfig | None = None,
) -> AgentGame:
    """A failed call or the spend cap ends the game early and comes back in the
    result, so the command line and the live server can each decide what that
    means."""
    before = provider.ledger.project_total()
    recorder = TurnRecorder()
    players = recorder.wrap(
        {
            name: AgentPlayer(
                name,
                walker,
                AdapterLLM(model=provider.settings.model, adapter=provider),
            )
            for name, walker in walkers.items()
        }
    )
    flow = DeadpanFlow(
        board=board, players=players, observer=observer, suppress_flow_events=True
    )
    failure = None
    path = None
    try:
        flow.kickoff(inputs=flow_inputs(seed, config))
    except (ProviderError, BudgetExceeded) as error:
        failure = error
    finally:
        after = provider.ledger.project_total()
        spent = {
            "calls": after.calls - before.calls,
            "prompt_tokens": after.prompt_tokens - before.prompt_tokens,
            "completion_tokens": after.completion_tokens - before.completion_tokens,
        }
        if after.usd is not None:
            spent["usd"] = round(after.usd - before.usd, 6)
        finished = flow.state.winner is not None
        # A game that made paid calls is kept even when it stopped part way, and
        # a finished game is kept either way. One that stopped before any reply
        # has nothing worth keeping.
        if spent["calls"] or finished:
            path = save_transcript(
                flow.state,
                transcripts,
                "agents",
                {
                    "model": provider.settings.model,
                    "finished": finished,
                    "spend": spent,
                },
                recorder.turns,
            )
            print(f"Transcript: {path}")
        print(f"This game: {spent}")
    return AgentGame(flow.state, path, failure)


def play_with_agents(
    seed: int,
    board: Board,
    walkers: dict[str, Player],
    provider: AzureProvider,
    transcripts: Path,
) -> GameState:
    game = play_agent_game(seed, board, walkers, provider, transcripts)
    if game.failure is not None:
        raise SystemExit(explain_failure(game.failure, provider.settings))
    return game.state


def check_azure():
    """`uv run --env-file .env check-azure`: where calls would go. It calls nothing."""
    settings = Settings()
    if settings.endpoint:
        print(f"Calls would go to {describe_endpoint(settings)}.")
    else:
        print("No endpoint is set, so a call would have nowhere to go.")
    if settings.missing:
        print(f"Not set: {', '.join(settings.missing)}.")
    else:
        print("The endpoint and the key are both set. The key is not shown.")


def plot():
    board = load_board(GameConfig().map_path)
    flow = DeadpanFlow(board=board, players={}, suppress_flow_events=True)
    print(flow.plot("deadpan_flow.html", show=False))
