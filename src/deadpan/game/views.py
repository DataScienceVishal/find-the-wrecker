"""What one player may know at one moment, and the prompt text built from it.

This module is the leak boundary. A view is built from the game state and one
seat, and holds only what that seat saw or what was said in public. Nothing in
a keeper's view may depend on who the wrecker is; tests/test_views.py swaps the
wrecker and checks that a keeper's prompt does not change.
"""

from typing import Literal

from pydantic import BaseModel, Field

from deadpan.game import prompts
from deadpan.game.board import Board, exits
from deadpan.game.state import Claim, GameState, Meeting, Sighting, Statement, Strike

Phase = Literal["act", "speak", "vote"]


class JobLine(BaseModel):
    label: str
    room: str
    needed: int
    done: int = 0


class View(BaseModel):
    seat: str
    role: Literal["keeper", "wrecker"]
    players: list[str]
    phase: Phase
    tick: int
    room: str
    exits: list[str]
    bell_room: str
    here: list[str] = Field(default_factory=list)
    bodies_here: list[str] = Field(default_factory=list)
    jobs: list[JobLine] = Field(default_factory=list)
    cover: list[JobLine] = Field(default_factory=list)
    seen: list[Sighting] = Field(default_factory=list)
    witnessed: list[Strike] = Field(default_factory=list)
    my_strikes: list[Strike] = Field(default_factory=list)
    ready_at: int | None = None
    bell_left: bool = True
    known_out: dict[str, Literal["taken", "ejected"]] = Field(default_factory=dict)
    meetings: list[Meeting] = Field(default_factory=list)
    meeting_now: Meeting | None = None
    retry_reason: str | None = None

    def claim_ticks(self) -> tuple[int, int]:
        """The first and last tick a statement may make claims about."""
        first = self.meetings[-1].tick + 1 if self.meetings else 1
        return first, self.tick


def view_for(state: GameState, board: Board, seat: str, phase: Phase) -> View:
    role = state.role_of(seat)
    room = state.positions[seat]
    by_id = {job.id: job for job in board.jobs}
    is_wrecker = role == "wrecker"
    return View(
        seat=seat,
        role=role,
        players=[s.name for s in state.seats],
        phase=phase,
        tick=state.tick,
        room=room,
        exits=exits(board, room),
        bell_room=board.start,
        here=[
            name
            for name in state.still_in()
            if name != seat and state.positions[name] == room
        ],
        bodies_here=list(state.bodies.get(room, [])),
        jobs=[
            JobLine(label=by_id[p.job].label, room=p.room, needed=p.needed, done=p.done)
            for p in state.jobs.get(seat, [])
        ],
        cover=[
            JobLine(label=by_id[j].label, room=by_id[j].room, needed=by_id[j].ticks)
            for j in state.cover
        ]
        if is_wrecker
        else [],
        seen=[s for s in state.sightings if s.seat == seat],
        witnessed=[s for s in state.strikes if seat in s.witnesses],
        my_strikes=[s for s in state.strikes if s.by == seat],
        ready_at=state.ready_at if is_wrecker else None,
        bell_left=seat not in state.bells_rung,
        known_out=_known_out(state, phase),
        meetings=list(state.meetings),
        meeting_now=_meeting_now(state, phase),
    )


def _known_out(state: GameState, phase: Phase) -> dict[str, str]:
    # Built from what meetings announced, never from state.out, which also
    # holds strikes that nobody has seen or found yet.
    return known_out(state.meetings, state.pending if phase != "act" else None)


def known_out(held: list[Meeting], current: Meeting | None) -> dict[str, str]:
    """Who the meetings in `held`, and `current` if there is one, announced as
    out: "taken" for a body, "ejected" for a player sent ashore."""
    known = {}
    for meeting in held:
        for name in meeting.announced_out:
            known.setdefault(name, "taken")
        if meeting.ejected is not None:
            known[meeting.ejected] = "ejected"
    if current is not None:
        for name in current.announced_out:
            known.setdefault(name, "taken")
    return known


def _meeting_now(state: GameState, phase: Phase) -> Meeting | None:
    if phase == "act" or state.pending is None:
        return None
    # Deep, because the meeting's statement list keeps growing after this
    # view is built, and a shallow copy would grow with it.
    return state.pending.model_copy(update={"votes": []}, deep=True)


def render(view: View) -> str:
    players = len(view.players)
    blocks = [
        ("RULES", prompts.RULES.format(players=players, keepers=players - 1)),
        ("YOU (only you see this)", _you(view)),
        ("WHAT YOU HAVE SEEN (only you)", _seen(view)),
        ("MEETINGS SO FAR (everyone)", _meetings(view)),
        ("YOUR TURN", _turn(view)),
    ]
    return "\n\n".join(f"{title}\n{body}" for title, body in blocks)


def _you(view: View) -> str:
    if view.role == "keeper":
        jobs = "; ".join(
            f"{j.label} (the {j.room}, {j.done} of {j.needed} done)" for j in view.jobs
        )
        lines = [f"You are {view.seat}, a keeper. Your jobs: {jobs or 'none'}."]
    else:
        taken = "; ".join(
            f"{s.target} at tick {s.tick} in the {s.room}" for s in view.my_strikes
        )
        cover = "; ".join(f"{j.label} (the {j.room})" for j in view.cover)
        lines = [
            f"You are {view.seat}, the wrecker. You have taken out: {taken or 'nobody yet'}.",
            f"You may strike in tick {view.ready_at} or later.",
            f"Cover jobs you can claim to be doing: {cover}.",
        ]
    if view.phase == "act":
        lines.append(f"You are in the {view.room}. Exits: {', '.join(view.exits)}.")
        lines.append(f"Here with you: {', '.join(view.here) or 'nobody'}.")
        if view.bodies_here:
            lines.append(f"Taken out and lying here: {', '.join(view.bodies_here)}.")
        bell = "you may ring it once" if view.bell_left else "you have already rung it"
        lines.append(f"The bell is in the {view.bell_room}; {bell}.")
    return "\n".join(lines)


def _seen(view: View) -> str:
    lines = []
    for s in view.seen:
        company = f"with {', '.join(s.others)}" if s.others else "alone"
        line = f"tick {s.tick:<4}{s.room:<12}{company}."
        if s.bodies:
            line += f" Taken out, lying here: {', '.join(s.bodies)}."
        lines.append(line)
    for s in view.witnessed:
        lines.append(
            f"At tick {s.tick} you saw {s.by} take out {s.target} in the {s.room}."
        )
    return "\n".join(lines) or "Nothing yet."


def _meetings(view: View) -> str:
    parts = [describe_meeting(m) for m in view.meetings]
    if view.meeting_now is not None:
        parts.append(describe_meeting(view.meeting_now, now=True))
    return "\n\n".join(parts) or "None yet."


def _turn(view: View) -> str:
    wrecker = view.role == "wrecker"
    if view.phase == "act":
        lines = [prompts.ACT.format(tick=view.tick + 1)]
        schema = prompts.ACT_SCHEMA_WRECKER if wrecker else prompts.ACT_SCHEMA_KEEPER
    elif view.phase == "speak":
        first, last = view.claim_ticks()
        lines = [
            prompts.SPEAK_WRECKER if wrecker else prompts.SPEAK_KEEPER,
            prompts.CLAIM_TICKS.format(first=first, last=last),
            prompts.CLAIM_SAW,
        ]
        schema = prompts.SPEAK_SCHEMA
    else:
        lines = [prompts.VOTE_WRECKER if wrecker else prompts.VOTE_KEEPER]
        schema = prompts.VOTE_SCHEMA
    if view.retry_reason:
        lines.append(prompts.RETRY.format(reason=view.retry_reason))
    lines.append(prompts.REPLY.format(schema=schema))
    return "\n".join(lines)


def describe_meeting(meeting: Meeting, now: bool = False) -> str:
    if meeting.cause == "body":
        why = f"who found {meeting.body} in the {meeting.body_room}"
    else:
        why = "who rang the bell"
    out = ", ".join(meeting.announced_out) or "nobody"
    header = (
        f"Meeting {meeting.number} at tick {meeting.tick}, called by "
        f"{meeting.called_by}, {why}. Out so far: {out}."
    )
    lines = [header + (" It is happening now." if now else "")]
    lines += [f"  {describe_statement(s)}" for s in meeting.statements]
    if not now:
        votes = ", ".join(
            f"{v.seat} skipped" if v.choice == "skip" else f"{v.seat} for {v.choice}"
            for v in meeting.votes
        )
        lines.append(f"  Votes: {votes or 'none'}.")
        if meeting.ejected is None:
            lines.append("  Nobody was sent ashore.")
        else:
            role = "the wrecker" if meeting.ejected_role == "wrecker" else "a keeper"
            lines.append(f"  {meeting.ejected} was sent ashore, and was {role}.")
    return "\n".join(lines)


def describe_statement(statement: Statement) -> str:
    claims = "; ".join(_describe_claim(c) for c in statement.claims) or "no claims"
    suspect = f"Suspects {statement.suspect}." if statement.suspect else "No suspect."
    text = f"{statement.seat}: {claims}. {suspect}"
    if statement.speech:
        text += f' "{statement.speech}"'
    return text


def _describe_claim(claim: Claim) -> str:
    company = f"saw {', '.join(claim.saw)}" if claim.saw else "alone"
    return f"tick {claim.tick} in the {claim.room} ({company})"
