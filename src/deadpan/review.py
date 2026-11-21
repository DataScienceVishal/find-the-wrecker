"""Commands that read a recorded game: `uv run replay` and `uv run truth`.

Neither calls an LLM. Both work from a transcript alone.
"""

import argparse
import json
from pathlib import Path

from deadpan.game.board import Board, load_board
from deadpan.game.state import GameState
from deadpan.game.table import render_game
from deadpan.game.truth import (
    ClaimCheck,
    check_claims,
    knowable_meetings,
    refuters_voting_for_the_wrecker,
    verdicts,
)


def load_transcript(path: Path) -> tuple[dict, GameState]:
    record = json.loads(path.read_text(encoding="utf-8"))
    return record, GameState.model_validate(record["state"])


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
    record, state = load_transcript(args.transcript)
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
    by_side = verdicts(checks)
    lines.append("")
    for side in ("keepers", "wrecker"):
        counts = ", ".join(
            f"{n} {verdict}" for verdict, n in by_side[side].most_common()
        )
        lines.append(f"Claims by the {side}: {counts or 'none'}.")
    knowable = knowable_meetings(checks)
    voted, holding = refuters_voting_for_the_wrecker(state, checks)
    lines.append(
        f"Meetings where a keeper's own sightings disproved a wrecker claim: "
        f"{len(knowable)} of {len(state.meetings)}."
    )
    if holding:
        lines.append(
            f"Keepers holding such a disproof who voted for the wrecker: {voted} of {holding}."
        )
    return "\n".join(lines)


def truth():
    parser = argparse.ArgumentParser(
        description="Check every claim in a recorded game against what happened."
    )
    parser.add_argument("transcript", type=Path)
    args = parser.parse_args()
    _, state = load_transcript(args.transcript)
    print(truth_text(state))
