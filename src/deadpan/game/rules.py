"""The game's rules as plain functions on a GameState.

Nothing here talks to a player. Every function takes actions or votes that
the referee has already accepted, and changes the state in a fixed order, so
the same seed and the same replies always give the same game.
"""

import random
from collections import Counter

from deadpan.game.board import Board
from deadpan.game.state import (
    GameConfig,
    GameState,
    JobProgress,
    Meeting,
    Seat,
    Sighting,
    Strike,
    TrailEntry,
    Vote,
)


def _williams_row(n: int) -> list[int]:
    # 0, 1, n - 1, 2, n - 2 and so on. Neighbours differ by 1, -2, 3, -4 and so
    # on, steps that for an even n all differ modulo n, so adding each of 0 to
    # n - 1 to every entry puts each index straight after each other one once.
    row, low, high = [0], 1, n - 1
    while len(row) < n:
        row.append(low)
        low += 1
        if len(row) < n:
            row.append(high)
            high -= 1
    return row


def seat_order(names: list[str], seed: int) -> list[str]:
    # The seeds of one block, those with the same seed // len(names), are the
    # rows of a Williams square (Williams 1949) over the names as shuffled for
    # that block. Within a block every name takes every place once and, with
    # an even number of names, sits straight after every other name once.
    # The generator is its own, so a shuffled deal draws the wrecker and the
    # jobs for each place as an unshuffled one does.
    block, row = divmod(seed, len(names))
    order = list(names)
    random.Random(f"{block}-seats").shuffle(order)
    return [order[(i + row) % len(order)] for i in _williams_row(len(order))]


def deal(seed: int, config: GameConfig, board: Board) -> GameState:
    names = seat_order(config.names, seed) if config.shuffle_names else config.names
    # One generator, drawn from in a fixed order: the wrecker, then each
    # keeper's jobs in seat order, then the cover jobs. Reordering the draws
    # would change every seed's game.
    rng = random.Random(seed)
    wrecker = rng.choice(names)
    by_id = {job.id: job for job in board.jobs}
    job_ids = list(by_id)

    jobs = {}
    for name in names:
        if name != wrecker:
            drawn = rng.sample(job_ids, config.jobs_per_keeper)
            jobs[name] = [
                JobProgress(job=j, room=by_id[j].room, needed=by_id[j].ticks)
                for j in drawn
            ]
    cover = rng.sample(job_ids, config.jobs_per_keeper)

    return GameState(
        seed=seed,
        config=config,
        seats=[
            Seat(name=name, role="wrecker" if name == wrecker else "keeper")
            for name in names
        ],
        wrecker=wrecker,
        jobs=jobs,
        cover=cover,
        positions={name: board.start for name in names},
        ready_at=config.first_strike,
    )


def resolve_tick(state: GameState, board: Board, actions: dict[str, dict]) -> None:
    """Play one tick. `actions` holds a checked action for every player still in."""
    state.tick += 1
    started_in = dict(state.positions)
    strike = _resolve_strike(state, actions[state.wrecker], started_in)

    rang = []
    for name in state.still_in():
        action = actions[name]
        target = ""
        if action["do"] == "move":
            state.positions[name] = action["to"]
            target = action["to"]
        elif action["do"] == "work":
            progress = state.unfinished_job(name, started_in[name])
            progress.done += 1
            target = progress.job
        elif action["do"] == "ring":
            # A ring is spent even when a body report wins the same tick.
            state.bells_rung.append(name)
            rang.append(name)
        elif action["do"] == "eliminate":
            target = action["target"]
        state.trail.append(
            TrailEntry(
                tick=state.tick,
                seat=name,
                action=action["do"],
                room=state.positions[name],
                target=target,
            )
        )

    seen = _record_sightings(state)
    _decide_after_tick(state)
    if state.winner is None:
        _call_meeting(state, strike, seen, rang)


def _resolve_strike(
    state: GameState, action: dict, started_in: dict[str, str]
) -> Strike | None:
    if action["do"] != "eliminate":
        return None
    target = action["target"]
    room = started_in[state.wrecker]
    witnesses = [
        name
        for name in state.still_in()
        if name not in (state.wrecker, target) and started_in[name] == room
    ]
    state.out[target] = "taken"
    state.bodies.setdefault(room, []).append(target)
    state.ready_at = state.tick + state.config.cooldown
    strike = Strike(
        tick=state.tick, by=state.wrecker, target=target, room=room, witnesses=witnesses
    )
    state.strikes.append(strike)
    return strike


def _record_sightings(state: GameState) -> dict[str, Sighting]:
    still_in = state.still_in()
    seen = {}
    for name in still_in:
        room = state.positions[name]
        seen[name] = Sighting(
            tick=state.tick,
            seat=name,
            room=room,
            others=[o for o in still_in if o != name and state.positions[o] == room],
            bodies=list(state.bodies.get(room, [])),
        )
    state.sightings.extend(seen.values())
    return seen


def _keepers_in(state: GameState) -> list[str]:
    return [name for name in state.still_in() if name != state.wrecker]


def _decide_after_tick(state: GameState) -> None:
    # The strike happens first in a tick, so parity is checked before jobs.
    keepers = _keepers_in(state)
    if len(keepers) <= 1:
        state.winner, state.reason = "wrecker", "parity"
    elif all(p.finished for name in keepers for p in state.jobs[name]):
        state.winner, state.reason = "keepers", "jobs"
    elif state.tick >= state.config.dawn:
        state.winner, state.reason = "keepers", "dawn"


def _call_meeting(
    state: GameState,
    strike: Strike | None,
    seen: dict[str, Sighting],
    rang: list[str],
) -> None:
    number = len(state.meetings) + 1
    for name in _keepers_in(state):
        if strike is not None and name in strike.witnesses:
            body, room = strike.target, strike.room
        elif seen[name].bodies:
            body, room = seen[name].bodies[0], seen[name].room
        else:
            continue
        state.pending = Meeting(
            number=number,
            tick=state.tick,
            called_by=name,
            cause="body",
            body=body,
            body_room=room,
        )
        return
    if rang:
        state.pending = Meeting(
            number=number, tick=state.tick, called_by=rang[0], cause="bell"
        )


def start_meeting(state: GameState) -> None:
    state.pending.announced_out = [
        seat.name for seat in state.seats if seat.name in state.out
    ]
    state.bodies.clear()


def speaking_order(state: GameState) -> list[str]:
    names = [seat.name for seat in state.seats]
    first = names.index(state.pending.called_by)
    rotated = names[first:] + names[:first]
    return [name for name in rotated if name not in state.out]


def tally(votes: list[Vote]) -> str | None:
    """The player sent ashore, or None after a tie at the top or a skip on top."""
    counts = Counter(vote.choice for vote in votes).most_common()
    if not counts:
        return None
    top, top_count = counts[0]
    if top == "skip" or (len(counts) > 1 and counts[1][1] == top_count):
        return None
    return top


def end_meeting(state: GameState, board: Board) -> None:
    meeting = state.pending
    meeting.ejected = tally(meeting.votes)
    if meeting.ejected is not None:
        state.out[meeting.ejected] = "ejected"
        meeting.ejected_role = state.role_of(meeting.ejected)
    state.meetings.append(meeting)
    state.pending = None

    for name in state.still_in():
        state.positions[name] = board.start
    state.ready_at = state.tick + state.config.cooldown

    if meeting.ejected == state.wrecker:
        state.winner, state.reason = "keepers", "sent ashore"
    elif len(_keepers_in(state)) <= 1:
        state.winner, state.reason = "wrecker", "parity"
