"""Programmes for the broadcast and server tests: each plays the games it is handed."""

import threading

from helpers import ISLAND, NAMES

from deadpan.game.rules import deal
from deadpan.game.state import GameConfig
from deadpan.game.turns import play_game
from deadpan.players.scripted import ScriptedPlayer
from deadpan.server.events import game_event
from deadpan.server.games import NextGame


class Stub:
    """Hands out the given plays in order; an exception in the list is raised instead."""

    # None of these games calls Azure, so stop() has no call in flight to wait for.
    call_timeout = 0.0
    calls_llm = False

    def __init__(self, *plays):
        self.plays = list(plays)
        self.asked = 0
        self.looked_ahead = threading.Event()

    def next_calls_llm(self):
        self.looked_ahead.set()
        return self.calls_llm

    def next_game(self):
        self.asked += 1
        play = self.plays.pop(0)
        if isinstance(play, Exception):
            raise play
        dealt = deal(7, GameConfig(), ISLAND)
        return NextGame(
            mode="live",
            played_by="scripted",
            opening=game_event("live", "scripted", dealt, ISLAND),
            play=play,
            calls_llm=self.calls_llm,
        )

    def outlook(self):
        return "live", 10


class LiveStub(Stub):
    """A Stub whose games the broadcast treats as live games with LLM players."""

    calls_llm = True


def scripted_game(observer):
    players = {name: ScriptedPlayer(name, 7, ISLAND) for name in NAMES}
    return play_game(7, GameConfig(), ISLAND, players, observer)


class Paused:
    """A scripted game that holds after its first tick until `go_on` is set."""

    def __init__(self):
        self.half_time = threading.Event()
        self.go_on = threading.Event()

    def __call__(self, observer):
        paused = self

        class Holding:
            def __getattr__(self, name):
                return getattr(observer, name)

            def tick(self, state):
                observer.tick(state)
                if state.tick == 1:
                    paused.half_time.set()
                    paused.go_on.wait(10)

        return scripted_game(Holding())
