"""A seat whose statements and votes come from an LLM agent.

Movement stays with the scripted walker: Python walks and the LLM talks, so a
game's calls are only the meetings'. Every turn is a fresh Agent.kickoff with
the seat's own rendered view and nothing else, so no memory carries one turn,
or another player's turn, into the next prompt.
"""

import json
import logging

from crewai import Agent, BaseLLM
from crewai.events.utils.console_formatter import (
    set_suppress_console_output,
    should_suppress_console_output,
)

from deadpan.game import prompts
from deadpan.game.views import View, render
from deadpan.llm.adapter import UnusableReply
from deadpan.players.base import Player


class _HideTokenEstimates(logging.Filter):
    """Drops CrewAI's note, printed on every call, that it is estimating a
    prompt's size. It has no tokenizer for this deployment, and the estimate is
    never used here: the adapter records Azure's own token counts."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.getMessage().startswith("Using an approximate input token")


logging.getLogger("crewai.llms.base_llm").addFilter(_HideTokenEstimates())


class AgentPlayer:
    def __init__(self, name: str, walker: Player, llm: BaseLLM):
        self.name = name
        self.walker = walker
        self.agent = Agent(
            role=prompts.AGENT_ROLE.format(name=name),
            goal=prompts.AGENT_GOAL,
            backstory=prompts.AGENT_BACKSTORY,
            llm=llm,
            allow_delegation=False,
            max_retry_limit=0,
            max_iter=1,
            inject_date=False,
            verbose=False,
        )

    def take_turn(self, view: View) -> dict | str:
        if view.phase == "act":
            return self.walker.take_turn(view)
        # CrewAI prints boxed panels around every kickoff, even with verbose off,
        # and only its own switch silences them.
        was_quiet = should_suppress_console_output()
        set_suppress_console_output(True)
        try:
            text = self.agent.kickoff(render(view)).raw
        except UnusableReply as problem:
            return f"No usable reply: {problem}"
        finally:
            set_suppress_console_output(was_quiet)
        return parse_reply(text)


def parse_reply(text: str) -> dict | str:
    """The JSON object in a reply, or the text itself when there is none.

    The text goes back unchanged so that the referee rejects it like any other bad
    reply, and the one-retry rule and the violation record work the same for every
    kind of player.
    """
    body = text.strip()
    if body.startswith("```"):
        body = body.split("\n", 1)[1] if "\n" in body else ""
        body = body.rsplit("```", 1)[0]
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        return text
    return parsed if isinstance(parsed, dict) else text
