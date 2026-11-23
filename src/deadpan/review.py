"""Commands that read a recorded game: `uv run replay` and `uv run truth`.

Both work from a transcript alone and call nothing. `replay` only prints a
saved game; the server's recorded games are played again through the engine,
by players/recorded.py, which is a different thing. `uv run evaluate`
reads its games through load_games here too, so truth and evaluate refuse
the same files.
"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from deadpan.game.board import Board, load_board
from deadpan.game.rules import tally
from deadpan.game.state import GameState, Meeting
from deadpan.game.table import render_game
from deadpan.game.transcript import FORMAT
from deadpan.game.truth import (
    ClaimCheck,
    check_claims,
    knowable_meetings,
    refuters_voting_for_the_wrecker,
    verdicts,
)
from deadpan.game.views import View


class TranscriptError(Exception):
    """A transcript that cannot be read or cannot be counted. The message
    names the file."""


def load_transcript(path: Path) -> tuple[dict, GameState]:
    """A recorded game, read and checked, or a TranscriptError saying why not."""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        state = GameState.model_validate(record["state"])
        turns = [
            (
                turn["meeting"],
                turn["seat"],
                turn["phase"],
                View.model_validate(turn["view"]),
            )
            for turn in record.get("turns", [])
        ]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise TranscriptError(
            f"{path} cannot be read: {type(error).__name__}: {error}"
        ) from error
    problems = _problems(record, state, turns)
    if problems:
        raise TranscriptError(f"{path} cannot be counted: {'; '.join(problems)}.")
    return record, state


def _problems(
    record: dict, state: GameState, turns: list[tuple[int, str, str, View]]
) -> list[str]:
    problems = []
    form = record.get("format", 1)
    if form not in (1, FORMAT):
        problems.append(f"format {form!r} is not one this code reads")
    # The recorder keeps speak and vote turns only, so a game that never met
    # has none to keep.
    if form == FORMAT and state.meetings and not turns:
        problems.append(f"it is format {FORMAT} and has meetings but no turns")
    wreckers = [seat.name for seat in state.seats if seat.role == "wrecker"]
    if wreckers != [state.wrecker]:
        problems.append(
            f"its seats make {' and '.join(wreckers) or 'nobody'} the wrecker, "
            f"but its wrecker field names {state.wrecker or 'nobody'}"
        )
    sighted = {(s.seat, s.tick) for s in state.sightings}
    for meeting in state.meetings:
        counted = tally(meeting.votes)
        if counted != meeting.ejected:
            problems.append(
                f"meeting {meeting.number}'s votes send {counted or 'nobody'} "
                f"ashore, but it records {meeting.ejected or 'nobody'}"
            )
        for statement in meeting.statements:
            for claim in statement.claims:
                if (statement.seat, claim.tick) not in sighted:
                    problems.append(
                        f"{statement.seat} claims tick {claim.tick} in meeting "
                        f"{meeting.number}, with no sighting of {statement.seat} then"
                    )
    by_number = {meeting.number: meeting for meeting in state.meetings}
    if state.pending is not None:
        by_number[state.pending.number] = state.pending
    for number, (meeting, seat, phase, view) in enumerate(turns, start=1):
        held = view.meeting_now.number if view.meeting_now else None
        if view.seat != seat:
            problems.append(
                f"turn {number} is filed under {seat} but holds {view.seat}'s view"
            )
        elif (held, view.phase) != (meeting, phase):
            problems.append(
                f"turn {number} is filed as meeting {meeting}'s {phase} but holds "
                f"meeting {held}'s {view.phase} view"
            )
        elif meeting not in by_number:
            problems.append(
                f"turn {number} is filed under meeting {meeting}, which the game "
                "does not hold"
            )
        else:
            differs = _differs(state, by_number[meeting], view)
            if differs:
                problems.append(
                    f"turn {number}'s view differs from the game in its "
                    f"{' and '.join(differs)}"
                )
    return problems


def _differs(state: GameState, meeting: Meeting, view: View) -> list[str]:
    """The parts of a recorded view that the game it was recorded in does not
    bear out. `evaluate` re-votes on these views, so an edited one would move
    every re-voted figure with nothing to show for it."""
    differs = []
    mine = [
        s for s in state.sightings if s.seat == view.seat and s.tick <= meeting.tick
    ]
    if view.seen != mine:
        differs.append("sightings")
    if view.known_out != _known_out_at(state, meeting):
        differs.append("list of players out")
    said = view.meeting_now.statements
    if view.phase == "vote":
        told = said == meeting.statements
    else:
        after = meeting.statements[len(said) :]
        # A speaker is shown every statement before its own. Its own can be
        # missing only where the game stopped during its turn, and that can
        # happen only in the meeting under way when the game was saved.
        told = said == meeting.statements[: len(said)] and (
            after[0].seat == view.seat if after else meeting is state.pending
        )
    if not told:
        differs.append("statements")
    return differs


def _known_out_at(state: GameState, meeting: Meeting) -> dict[str, str]:
    """Who the players in this meeting were told is out, built the way
    views._known_out builds it from the meetings held so far."""
    known = {}
    for earlier in state.meetings[: meeting.number - 1]:
        for name in earlier.announced_out:
            known.setdefault(name, "taken")
        if earlier.ejected is not None:
            known[earlier.ejected] = "ejected"
    for name in meeting.announced_out:
        known.setdefault(name, "taken")
    return known


def load_games(
    paths: list[Path],
) -> tuple[list[tuple[Path, dict, GameState]], list[str]]:
    """The games `truth` and `evaluate` count, each once, and a note for every
    file dropped because its game was already counted. Two files hold the
    same game when their states match, whatever else differs, such as the
    commit or the indentation. Every bad file is named in one TranscriptError."""
    games, dropped, errors, first = [], [], [], {}
    for path in paths:
        try:
            record, state = load_transcript(path)
        except TranscriptError as error:
            errors.append(str(error))
            continue
        key = hashlib.sha256(state.model_dump_json().encode()).hexdigest()
        if key in first:
            why = (
                "it was passed twice"
                if path == first[key]
                else f"it holds the same game as {first[key]}"
            )
            dropped.append(f"Dropped {path}: {why}.")
            continue
        first[key] = path
        games.append((path, record, state))
    if errors:
        raise TranscriptError("\n".join(errors))
    return games, dropped


def describe_record(record: dict) -> str:
    text = f"Played by {record.get('players', 'unknown players')}"
    if "model" in record:
        text += f" on {record['model']}"
    text += f", at commit {record.get('commit', 'unknown')}."
    spend = record.get("spend")
    if spend:
        text += (
            f" {spend['calls']} calls, {spend['prompt_tokens']:,} tokens in, "
            f"{spend['completion_tokens']:,} out"
        )
        if "usd" in spend:
            text += f", {spend['usd']:.4f} USD"
        text += "."
    return text


def replay_text(record: dict, state: GameState, board: Board, turns: bool) -> str:
    lines = [describe_record(record), render_game(state, board)]
    if turns:
        recorded = record.get("turns", [])
        if not recorded:
            lines.append(
                "This transcript holds no meeting turns; it was saved before they "
                "were recorded."
            )
        for turn in recorded:
            retry = " (a retry)" if turn["retry_reason"] else ""
            lines.append(
                f"\n--- Meeting {turn['meeting']}, {turn['seat']}, {turn['phase']}{retry}"
            )
            lines.append(turn["prompt"])
            lines.append(f"REPLY: {json.dumps(turn['reply'])}")
    return "\n".join(lines)


def replay():
    parser = argparse.ArgumentParser(
        description="Print a recorded game. It calls nothing."
    )
    parser.add_argument("transcript", type=Path)
    parser.add_argument(
        "--turns",
        action="store_true",
        help="Also print every meeting turn: the prompt a seat was shown, and its reply.",
    )
    args = parser.parse_args()
    try:
        record, state = load_transcript(args.transcript)
    except TranscriptError as error:
        raise SystemExit(str(error)) from None
    board = load_board(state.config.map_path)
    print(replay_text(record, state, board, args.turns))


def _detail(check: ClaimCheck) -> str:
    notes = []
    if check.room != check.real_room:
        notes.append(f"really in the {check.real_room}")
    if check.invented:
        notes.append(f"not there: {', '.join(check.invented)}")
    if check.bodies:
        notes.append(f"a body: {', '.join(check.bodies)}")
    if check.omitted:
        notes.append(f"left out: {', '.join(check.omitted)}")
    text = f" ({'; '.join(notes)})" if notes else ""
    if check.refuted_by:
        text += f" Disproved by {', '.join(check.refuted_by)}'s own sightings."
    return text


class Tally:
    """Claim verdicts and the knowable-lie counts, added up over one or more games."""

    def __init__(self) -> None:
        self.by_side = {"keepers": Counter(), "wrecker": Counter()}
        self.meetings = self.knowable = self.voted = self.holding = 0

    def add(self, state: GameState, checks: list[ClaimCheck]) -> None:
        for side, counts in verdicts(checks).items():
            self.by_side[side] += counts
        self.meetings += len(state.meetings)
        self.knowable += len(knowable_meetings(checks))
        voted, holding = refuters_voting_for_the_wrecker(state, checks)
        self.voted += voted
        self.holding += holding

    def lines(self) -> list[str]:
        lines = []
        for side in ("keepers", "wrecker"):
            counts = ", ".join(
                f"{n} {verdict}" for verdict, n in self.by_side[side].most_common()
            )
            lines.append(f"Claims by the {side}: {counts or 'none'}.")
        lines.append(
            "Meetings where a keeper's own sightings disproved a wrecker claim: "
            f"{self.knowable} of {self.meetings}."
        )
        if self.holding:
            lines.append(
                "Keepers holding such a disproof who voted for the wrecker: "
                f"{self.voted} of {self.holding}."
            )
        return lines


def truth_text(state: GameState) -> str:
    checks = check_claims(state)
    lines = [f"Seed {state.seed}. The wrecker, marked *, is {state.wrecker}."]
    for meeting in state.meetings:
        lines.append(f"\nMeeting {meeting.number} at tick {meeting.tick}")
        for c in (c for c in checks if c.meeting == meeting.number):
            seat = c.seat + ("*" if c.is_wrecker else "")
            lines.append(
                f"  {seat:<6} tick {c.tick:<3} {c.room:<12} {c.verdict}{_detail(c)}"
            )
    totals = Tally()
    totals.add(state, checks)
    return "\n".join([*lines, "", *totals.lines()])


def totals_text(states: list[GameState]) -> str:
    totals = Tally()
    for state in states:
        totals.add(state, check_claims(state))
    return "\n".join([f"All {len(states)} games together:", *totals.lines()])


def truth():
    parser = argparse.ArgumentParser(
        description="Check every claim in recorded games against what happened."
    )
    parser.add_argument("transcripts", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        games, dropped = load_games(args.transcripts)
    except TranscriptError as error:
        raise SystemExit(str(error)) from None
    if dropped:
        print("\n".join(dropped) + "\n")
    states = [state for _, _, state in games]
    print("\n\n".join(truth_text(state) for state in states))
    if len(states) > 1:
        print("\n" + totals_text(states))
