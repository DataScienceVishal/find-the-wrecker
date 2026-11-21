"""A spectator's record of a whole game, with nothing hidden."""

from deadpan.game.board import Board
from deadpan.game.state import GameState, Meeting
from deadpan.game.views import describe_meeting

ENDINGS = {
    "sent ashore": "the wrecker was sent ashore",
    "jobs": "every keeper still in finished their jobs",
    "dawn": "dawn came",
    "parity": "only one keeper was left",
}


def render_game(state: GameState, board: Board) -> str:
    lines = [
        f"Deadpan, seed {state.seed}, map {board.name}. The wrecker is {state.wrecker}."
    ]
    meetings = {meeting.tick: meeting for meeting in state.meetings}
    for tick in range(1, state.tick + 1):
        for strike in state.strikes:
            if strike.tick == tick:
                saw = (
                    f"{', '.join(strike.witnesses)} saw it."
                    if strike.witnesses
                    else "Nobody saw."
                )
                lines.append(
                    f"tick {tick:>2}  {strike.by} took out {strike.target} "
                    f"in the {strike.room}. {saw}"
                )
        if tick in meetings:
            meeting = meetings[tick]
            if meeting.cause == "body":
                lines.append(f"tick {tick:>2}  {_finding(state, meeting)}")
            lines.append(describe_meeting(meeting))

    winner = "Keepers win" if state.winner == "keepers" else "The wrecker wins"
    fallbacks = sum(v.fell_back for v in state.violations)
    lines.append(
        f"{winner} at tick {state.tick}: {ENDINGS[state.reason]}. "
        f"{len(state.violations)} violations, {fallbacks} fallbacks."
    )
    return "\n".join(lines)


def _finding(state: GameState, meeting: Meeting) -> str:
    text = f"{meeting.called_by} found {meeting.body} in the {meeting.body_room}"
    for sighting in state.sightings:
        if (
            sighting.tick == meeting.tick
            and sighting.seat == meeting.called_by
            and sighting.room == meeting.body_room
            and sighting.others
        ):
            text += f", with {', '.join(sighting.others)} there"
    return text + "."
