"""`uv run evaluate`: re-vote recorded meetings with other keepers, and compare.

For every meeting in a transcript that kept its turns, each keeper's recorded
vote view is handed to a rule-based detective, to the vote rule of the scripted
keepers in players/scripted.py, and to random voters, while the wrecker's own
recorded vote stays as it was. No LLM is asked anything: every kind of keeper
is compared on exactly the evidence the recorded keepers had. The random row is
exact, not sampled: every combination of random keeper votes is tallied. A
keeper picks one of the others still in, or skip, so with six players a meeting
has at most 7,776 combinations, 6 choices for 5 keepers.
"""

import argparse
import itertools
import math
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field

from deadpan.game.rules import tally
from deadpan.game.state import GameState, Meeting, Vote
from deadpan.game.truth import check_claims, wrecker_refuters
from deadpan.game.views import View
from deadpan.players.detective import choose
from deadpan.players.scripted import ScriptedPlayer
from deadpan.review import TranscriptError, load_games


class MeetingResult(BaseModel):
    seed: int
    meeting: int
    knowable: bool
    recorded: str
    detective: str
    scripted_rule: str
    own_sightings: str
    random_wrecker: float
    random_keeper: float
    always_skip: str
    refuters: list[str] = Field(default_factory=list)
    recorded_refuter_votes: int = 0
    detective_refuter_votes: int = 0
    keeper_votes: int = 0
    recorded_for_wrecker: int = 0
    wrecker: str = ""
    # Every recorded vote in the meeting, the wrecker's included.
    recorded_votes: dict[str, str] = Field(default_factory=dict)
    # The game's players in seat order, which a batch draws from each seed.
    seat_order: list[str] = Field(default_factory=list)


# The first row's label for each value of a transcript's `players` field.
VOTERS = {"agents": "LLM", "scripted": "scripted"}


def vote_views(record: dict) -> dict[int, dict[str, View]]:
    """Per meeting, the first vote view each seat was shown; a retry repeats it."""
    views: dict[int, dict[str, View]] = {}
    for turn in record.get("turns", []):
        if turn["phase"] == "vote":
            seats = views.setdefault(turn["meeting"], {})
            seats.setdefault(turn["seat"], View.model_validate(turn["view"]))
    return views


def revote(state: GameState, meeting: Meeting, choices: dict[str, str]) -> str | None:
    """Who goes ashore if each keeper votes as `choices` says and the wrecker as
    it did."""
    return tally(
        [
            vote
            if vote.seat == state.wrecker
            else Vote(seat=vote.seat, choice=choices[vote.seat])
            for vote in meeting.votes
        ]
    )


def _who(state: GameState, ejected: str | None) -> str:
    if ejected is None:
        return "nobody"
    return "wrecker" if ejected == state.wrecker else "keeper"


def random_votes(view: View) -> list[str]:
    """Every vote a RandomPlayer can cast from this view. It picks uniformly."""
    others = [p for p in view.players if p != view.seat and p not in view.known_out]
    return [*others, "skip"]


def random_odds(
    state: GameState, meeting: Meeting, views: dict[str, View]
) -> tuple[float, float]:
    """The chance that random keepers send the wrecker ashore, and a keeper."""
    keepers = [vote.seat for vote in meeting.votes if vote.seat != state.wrecker]
    ashore = Counter()
    for choices in itertools.product(*(random_votes(views[k]) for k in keepers)):
        ejected = revote(state, meeting, dict(zip(keepers, choices, strict=True)))
        ashore[_who(state, ejected)] += 1
    combinations = sum(ashore.values())
    return ashore["wrecker"] / combinations, ashore["keeper"] / combinations


def meeting_results(
    record: dict, state: GameState
) -> tuple[list[MeetingResult], list[str]]:
    """Every meeting re-voted, and a note for each meeting left out.

    A meeting is left out when a keeper who voted in it has no recorded vote
    view. Keeping that keeper's recorded vote would put it inside the
    detective and random rows.
    """
    views_by_meeting = vote_views(record)
    checks = check_claims(state)
    results, left_out = [], []
    for meeting in state.meetings:
        views = views_by_meeting.get(meeting.number, {})
        missing = [
            vote.seat
            for vote in meeting.votes
            if vote.seat != state.wrecker and vote.seat not in views
        ]
        if missing:
            left_out.append(
                f"seed {state.seed} meeting {meeting.number}, "
                f"which has no vote view for {', '.join(missing)}"
            )
            continue
        refuters = wrecker_refuters(checks, meeting.number)
        detective = {seat: choose(view) for seat, view in views.items()}
        # A scripted player needs a board only to move; its vote reads the
        # view alone, so evaluate never has to find the map file.
        scripted = {
            seat: ScriptedPlayer(seat, state.seed, None).take_turn(view)["vote"]
            for seat, view in views.items()
        }
        own = {
            seat: ScriptedPlayer(seat, state.seed, None).own_vote(view)
            for seat, view in views.items()
        }
        recorded = {vote.seat: vote.choice for vote in meeting.votes}
        keepers = [seat for seat in recorded if seat != state.wrecker]
        random_wrecker, random_keeper = random_odds(state, meeting, views)
        results.append(
            MeetingResult(
                seed=state.seed,
                meeting=meeting.number,
                knowable=bool(refuters),
                recorded=_who(state, meeting.ejected),
                detective=_who(state, revote(state, meeting, detective)),
                scripted_rule=_who(state, revote(state, meeting, scripted)),
                own_sightings=_who(state, revote(state, meeting, own)),
                random_wrecker=random_wrecker,
                random_keeper=random_keeper,
                always_skip=_who(
                    state, revote(state, meeting, dict.fromkeys(views, "skip"))
                ),
                refuters=refuters,
                recorded_refuter_votes=sum(
                    recorded.get(k) == state.wrecker for k in refuters
                ),
                detective_refuter_votes=sum(
                    detective.get(k) == state.wrecker for k in refuters
                ),
                keeper_votes=len(keepers),
                recorded_for_wrecker=sum(recorded[k] == state.wrecker for k in keepers),
                wrecker=state.wrecker,
                recorded_votes=recorded,
                seat_order=[seat.name for seat in state.seats],
            )
        )
    return results, left_out


def mcnemar_p(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value from the two kinds of disagreement."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2**n
    return min(1.0, 2 * tail)


def p_text(p: float) -> str:
    # An exact p can be far smaller than three decimal places can show.
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


def _rate(results: list[MeetingResult], side: str, outcome: str) -> str:
    if side == "random":
        field = "random_wrecker" if outcome == "wrecker" else "random_keeper"
        expected = sum(getattr(r, field) for r in results)
        return f"{expected:.1f} of {len(results)}"
    hits = sum(getattr(r, side) == outcome for r in results)
    return f"{hits} of {len(results)}"


def _without_a_disproof(results: list[MeetingResult]) -> tuple[int, int]:
    """Recorded votes for the wrecker, and seats, among keepers holding no disproof."""
    seats = sum(r.keeper_votes - len(r.refuters) for r in results)
    votes = sum(r.recorded_for_wrecker - r.recorded_refuter_votes for r in results)
    return votes, seats


def _votes_for(
    results: list[MeetingResult], key: Callable[[MeetingResult, str], str | int]
) -> tuple[Counter, Counter]:
    """Recorded keeper votes for each player, and the keeper seats that could
    have cast one, keyed by what `key` gives for the player, its name or its
    place, and whether it was the wrecker. Everyone still in votes, so the
    voters are the players a keeper could pick.
    """
    votes, seats = Counter(), Counter()
    for r in results:
        for keeper, choice in r.recorded_votes.items():
            if keeper == r.wrecker:
                continue
            for name in r.recorded_votes:
                if name != keeper:
                    cell = key(r, name), name == r.wrecker
                    seats[cell] += 1
                    votes[cell] += choice == name
    return votes, seats


def votes_by_name(results: list[MeetingResult]) -> tuple[Counter, Counter]:
    return _votes_for(results, lambda r, name: name)


def votes_by_place(results: list[MeetingResult]) -> tuple[Counter, Counter]:
    # Place 1 is the first name in the game's seat order.
    return _votes_for(results, lambda r, name: r.seat_order.index(name) + 1)


def _count_lines(
    votes: Counter, seats: Counter, label: Callable[[str | int], str] = str
) -> list[str]:
    rows = []
    for key in sorted({key for key, _ in seats}):
        shares = [
            f"{kind} {votes[key, wrecker]} of {seats[key, wrecker]}"
            if seats[key, wrecker]
            else f"never {kind}"
            for wrecker, kind in ((False, "innocent"), (True, "the wrecker"))
        ]
        rows.append((label(key), *shares))
    width = max((len(row[0]) for row in rows), default=0) + 2
    # The pilot's lines have always used 20; a longer share widens the column.
    share_width = max([20] + [len(row[1]) + 2 for row in rows])
    return [
        f"  {name:<{width}}{innocent:<{share_width}}{wrecker}"
        for name, innocent, wrecker in rows
    ]


def evaluate_text(results: list[MeetingResult], games: int, voters: str = "LLM") -> str:
    """The comparison, with `voters` naming the players whose votes were recorded."""
    knowable = [r for r in results if r.knowable]
    unknowable = [r for r in results if not r.knowable]
    counts = f"{len(knowable)} knowable, {len(unknowable)} not"
    heading = voters[0].upper() + voters[1:]
    # main refuses a seed saved twice for the same players, so a seed is a game.
    met = len({r.seed for r in results})
    lines = [
        f"Meetings re-voted: {len(results)} from {met} of the {games} games; {counts}.",
        "",
        "Wrecker sent ashore (all / knowable / not knowable), then a keeper sent ashore:",
    ]
    for side, label in (
        ("recorded", voters),
        ("detective", "detective"),
        ("scripted_rule", "scripted rule"),
        ("own_sightings", "own sightings"),
        ("random", "random"),
        ("always_skip", "always skip"),
    ):
        lines.append(
            f"  {label:<13} {_rate(results, side, 'wrecker'):>9} / "
            f"{_rate(knowable, side, 'wrecker'):>8} / {_rate(unknowable, side, 'wrecker'):>8}"
            f"   keeper: {_rate(results, side, 'keeper')}"
        )
    lines.append(
        "  (random: expected counts, exact over every combination of random votes)"
    )
    holding = sum(len(r.refuters) for r in results)
    recorded_holding = sum(r.recorded_refuter_votes for r in results)
    lines.append("")
    lines.append(
        "Keepers holding a disproof who voted for the wrecker: "
        f"{voters} {recorded_holding} of {holding}, "
        f"detective {sum(r.detective_refuter_votes for r in results)} of {holding}."
    )
    # The rate without a disproof is what the rate with one has to beat
    # before the voters can be said to have used it. Split by meeting, because in
    # a meeting nobody could decide by evidence the keepers may still find the
    # wrecker some other way, and pooling the two kinds hides that.
    in_votes, in_seats = _without_a_disproof(knowable)
    out_votes, out_seats = _without_a_disproof(unknowable)
    lines.append(
        f"{heading} keepers with no disproof who voted for the wrecker: "
        f"{in_votes + out_votes} of {in_seats + out_seats}; "
        f"{in_votes} of {in_seats} in knowable meetings, "
        f"{out_votes} of {out_seats} in the rest."
    )
    only_recorded = sum(
        r.recorded == "wrecker" and r.detective != "wrecker" for r in knowable
    )
    only_detective = sum(
        r.detective == "wrecker" and r.recorded != "wrecker" for r in knowable
    )
    lines.append(
        "Knowable meetings where only one table sent the wrecker ashore: "
        f"only {voters} {only_recorded}, only detective {only_detective}, "
        f"McNemar {p_text(mcnemar_p(only_recorded, only_detective))}."
    )
    # By name, so a run can show whether keepers' votes follow a name rather
    # than what its player did. One deal cannot separate the two; many can.
    lines.append("")
    lines.append(
        f"{heading} keepers' votes for each player, out of the seats that could "
        "cast one:"
    )
    lines += _count_lines(*votes_by_name(results))
    lines.append("")
    if len({tuple(r.seat_order) for r in results}) > 1:
        lines.append(
            f"{heading} keepers' votes for each place in the seat order, out of "
            "the seats that could cast one:"
        )
        lines += _count_lines(*votes_by_place(results), lambda place: f"place {place}")
    else:
        lines.append(
            "Every game here seated the players in the same order, so these "
            "counts cannot tell a name from its place in that order."
        )
    return "\n".join(lines)


def kind_of_player(record: dict) -> str:
    """Who played a recorded game: scripted players, or the LLM that did."""
    if record.get("players") == "scripted":
        return "scripted players"
    return record.get("model") or record.get("players", "unknown players")


def _names(paths: list[Path]) -> str:
    return ", ".join(path.name for path in paths)


def _the_rest(groups: dict[str, list[Path]], joint: str) -> str:
    # The largest group is "the rest", so a batch with one odd file names
    # that file and not the other 59.
    largest = max(groups, key=lambda key: len(groups[key]))
    named = [
        f"{_names(paths)} {joint} {key}"
        for key, paths in groups.items()
        if key != largest
    ]
    return "; ".join([*named, f"the rest {joint} {largest}"])


def refusals(loaded: list[tuple[Path, dict, GameState]]) -> list[str]:
    """Why these games cannot share one table, if they cannot.

    The first row is the recorded voters, so it holds one kind of player: a
    run with LLM and scripted games together would put scripted votes in the
    LLM row. A seed saved twice for the same players, as main.py saves a
    second game of a seed beside the first, would count that seed twice. Games
    seated in the listed order beside games seated by their seeds would carry
    the pilot's tie between a name and its place into the counts by place.
    """
    problems = []
    kinds: dict[str, list[Path]] = {}
    seeds: dict[tuple[str, int], list[Path]] = {}
    seatings: dict[str, list[Path]] = {}
    for path, record, state in loaded:
        kind = kind_of_player(record)
        kinds.setdefault(kind, []).append(path)
        seeds.setdefault((kind, state.seed), []).append(path)
        seating = (
            "by their seeds" if state.config.shuffle_names else "in the listed order"
        )
        seatings.setdefault(seating, []).append(path)
    if len(kinds) > 1:
        problems.append(
            "These transcripts mix kinds of player, and one table holds one "
            f"kind: {_the_rest(kinds, 'by')}."
        )
    if len(seatings) > 1:
        problems.append(
            "These transcripts mix games seated in the listed order with games "
            "seated by their seeds, and one table holds one way: "
            f"{_the_rest(seatings, 'seated')}."
        )
    for (_, seed), paths in seeds.items():
        if len(paths) > 1:
            problems.append(
                f"Seed {seed} is saved more than once for the same players: "
                f"{_names(paths)}. Pass one of them."
            )
    return problems


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Re-vote recorded meetings with the detective, the scripted rule with "
            "and without the caller's suspect, and random keepers."
        )
    )
    parser.add_argument("transcripts", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        loaded, notes = load_games(args.transcripts)
    except TranscriptError as error:
        raise SystemExit(str(error)) from None
    problems = refusals(loaded)
    if problems:
        raise SystemExit("\n".join(problems))
    players = loaded[0][1].get("players", "unknown")
    voters = VOTERS.get(players, players)
    if voters == "scripted":
        notes.append(
            "No LLM played these games: every seat was a scripted player, so the "
            "first row holds the scripted keepers' own votes."
        )
    results, games, skipped, unfinished, left_out = [], 0, [], [], []
    commits: dict[str, list[Path]] = {}
    for path, record, state in loaded:
        # load_games refused any format 2 file with meetings and no turns, so
        # a game with meetings and no turns here was saved before format 2.
        if state.meetings and not record.get("turns"):
            skipped.append(path.name)
            continue
        games += 1
        commits.setdefault(record.get("commit", "unknown"), []).append(path)
        if state.winner is None:
            cut = state.pending
            unfinished.append(
                path.name + (f" (meeting {cut.number} cut off part way)" if cut else "")
            )
        revoted, missing = meeting_results(record, state)
        results.extend(revoted)
        left_out.extend(missing)
    if skipped:
        notes.append(f"Skipped, saved before turns were kept: {', '.join(skipped)}.")
    if unfinished:
        notes.append(
            "Unfinished, so counted only up to the last meeting that ended: "
            f"{', '.join(unfinished)}."
        )
    if len(commits) > 1:
        notes.append(f"Recorded at {len(commits)} commits: {_the_rest(commits, 'at')}.")
    notes += [f"Left out of the re-vote: {note}." for note in left_out]
    if notes:
        print("\n".join(notes) + "\n")
    print(evaluate_text(results, games, voters))
