"""Plays one game of Deadpan through a CrewAI Flow.

The Flow only decides which step runs next. Every rule lives in deadpan.game,
so turns.play_game can play the same game without CrewAI, and a test checks
that the two agree.
"""

import argparse
from typing import Literal

from crewai.flow import Flow, listen, router, start

from deadpan.game.board import Board, load_board
from deadpan.game.rules import deal
from deadpan.game.state import GameConfig, GameState
from deadpan.game.table import render_game
from deadpan.game.turns import play_until_meeting, run_meeting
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
    parser = argparse.ArgumentParser(
        description="Play one game of Deadpan with scripted players."
    )
    parser.add_argument("--seed", type=int, default=0)
    seed = parser.parse_args().seed
    config = GameConfig()
    board = load_board(config.map_path)
    players = {name: ScriptedPlayer(name, seed, board) for name in config.names}
    flow = DeadpanFlow(board=board, players=players, suppress_flow_events=True)
    flow.kickoff(inputs={"seed": seed})


def plot():
    board = load_board(GameConfig().map_path)
    flow = DeadpanFlow(board=board, players={}, suppress_flow_events=True)
    print(flow.plot("deadpan_flow.html", show=False))
