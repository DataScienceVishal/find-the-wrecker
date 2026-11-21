"""Plays one game of Deadpan through a CrewAI Flow.

The Flow only decides which step runs next. Every rule lives in deadpan.game,
so turns.play_game can play the same game without CrewAI, and a test checks
that the two agree.
"""

import argparse
from pathlib import Path
from typing import Literal

from crewai.flow import Flow, listen, router, start

from deadpan.game.board import Board, load_board
from deadpan.game.rules import deal
from deadpan.game.state import GameConfig, GameState
from deadpan.game.table import render_game
from deadpan.game.transcript import save_transcript
from deadpan.game.turns import play_until_meeting, run_meeting
from deadpan.llm.adapter import AzureProvider
from deadpan.llm.bridge import AdapterLLM
from deadpan.players.agent import AgentPlayer
from deadpan.players.base import Player
from deadpan.players.scripted import ScriptedPlayer

# The fields deal() fills in. Everything else keeps its default, and the
# state's `id` belongs to the Flow, so the dealt state is copied field by field.
DEALT = ("seats", "wrecker", "jobs", "cover", "positions", "ready_at")


class DeadpanFlow(Flow[GameState]):
    def __init__(self, board: Board, players: dict[str, Player], **kwargs):
        super().__init__(**kwargs)
        # Kept off the state: the map and the players are not game data.
        self.board = board
        self.players = players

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
        play_until_meeting(self.state, self.board, self.players)

    @router(play_ticks)
    def after_ticks(self) -> Literal["meeting", "game_over"]:
        return "game_over" if self.state.winner else "meeting"

    @listen("meeting")
    def hold_meeting(self):
        run_meeting(self.state, self.board, self.players)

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
    args = parser.parse_args()
    config = GameConfig()
    board = load_board(config.map_path)
    walkers = {name: ScriptedPlayer(name, args.seed, board) for name in config.names}
    if not args.agents:
        flow = DeadpanFlow(board=board, players=walkers, suppress_flow_events=True)
        flow.kickoff(inputs={"seed": args.seed})
        return
    play_with_agents(args.seed, board, walkers)


def play_with_agents(seed: int, board: Board, walkers: dict[str, Player]) -> None:
    provider = AzureProvider()
    before = provider.ledger.project_total()
    players = {
        name: AgentPlayer(
            name, walker, AdapterLLM(model=provider.settings.model, adapter=provider)
        )
        for name, walker in walkers.items()
    }
    flow = DeadpanFlow(board=board, players=players, suppress_flow_events=True)
    try:
        flow.kickoff(inputs={"seed": seed})
    finally:
        # Saved even when the game stops part way, because the calls made so far
        # have been paid for.
        after = provider.ledger.project_total()
        spent = {
            "calls": after.calls - before.calls,
            "prompt_tokens": after.prompt_tokens - before.prompt_tokens,
            "completion_tokens": after.completion_tokens - before.completion_tokens,
        }
        if after.usd is not None:
            spent["usd"] = round(after.usd - before.usd, 6)
        path = save_transcript(
            flow.state,
            Path("transcripts"),
            "agents",
            {
                "model": provider.settings.model,
                "finished": flow.state.winner is not None,
                "spend": spent,
            },
        )
        print(f"Transcript: {path}")
        print(f"This game: {spent}")


def plot():
    board = load_board(GameConfig().map_path)
    flow = DeadpanFlow(board=board, players={}, suppress_flow_events=True)
    print(flow.plot("deadpan_flow.html", show=False))
