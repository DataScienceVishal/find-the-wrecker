from typing import Protocol

from deadpan.game.views import View


class Player(Protocol):
    """Anything that can take a turn: scripted, an LLM agent, or a person.

    It returns the raw reply, unchecked. The referee judges every reply in one
    place, whoever sent it.
    """

    def take_turn(self, view: View) -> dict: ...
