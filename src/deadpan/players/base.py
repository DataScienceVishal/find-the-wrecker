from typing import Protocol

from deadpan.game.views import View


class Player(Protocol):
    """Anything that can take a turn: a scripted, random or canned player, an
    LLM seat, a seat from a recorded game, or the detective.

    It returns the raw reply, unchecked. The referee judges every reply in one
    place, whoever sent it.
    """

    def take_turn(self, view: View) -> dict: ...
