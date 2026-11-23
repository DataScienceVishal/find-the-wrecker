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

    def stop_calls(self):
        pass


class LiveStub(Stub):
    """A Stub whose games the broadcast treats as live games with LLM players."""

    calls_llm = True


def scripted_game(observer):
    players = {name: ScriptedPlayer(name, 7, ISLAND) for name in NAMES}
    return play_game(7, GameConfig(), ISLAND, players, observer)


class Paused:
    """A scripted game that holds after each of the given ticks, the first one
    if none is given, until the test sets that tick's event in `go`.
    `half_time` and `go_on` are the first hold's two events."""

    def __init__(self, *ticks):
        self.at = {tick: threading.Event() for tick in ticks or (1,)}
        self.go = {tick: threading.Event() for tick in ticks or (1,)}
        first = min(self.at)
        self.half_time, self.go_on = self.at[first], self.go[first]

    def __call__(self, observer):
        paused = self

        class Holding:
            def __getattr__(self, name):
                return getattr(observer, name)

            def tick(self, state):
                observer.tick(state)
                if state.tick in paused.at:
                    paused.at[state.tick].set()
                    # Raised rather than played on, so that a test which never
                    # lets the game go on fails here and not at a later count.
                    if not paused.go[state.tick].wait(10):
                        raise TimeoutError(
                            f"nothing let the game go on after tick {state.tick}"
                        )

        return scripted_game(Holding())
