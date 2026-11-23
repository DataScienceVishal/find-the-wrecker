"""`uv run evaluate`: re-vote recorded meetings with other keepers, and compare.

For every meeting in a transcript that kept its turns, each keeper's recorded
vote view is handed to a rule-based detective, to the vote rule of the scripted
keepers in players/scripted.py, and to random voters, while the wrecker's own
recorded vote stays as it was. No LLM is asked anything: every kind of keeper
is compared on exactly the evidence the LLM keepers had. The random row is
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
from deadpan.game.truth import check_claims
from deadpan.game.views import View
from deadpan.players.detective import DetectivePlayer
from deadpan.players.scripted import ScriptedPlayer
from deadpan.review import TranscriptError, load_games


class MeetingResult(BaseModel):
    seed: int
    meeting: int
    knowable: bool
    llm: str
    detective: str
    scripted_rule: str
    random_wrecker: float
    random_keeper: float
    always_skip: str
    refuters: list[str] = Field(default_factory=list)
    llm_refuter_votes: int = 0
    detective_refuter_votes: int = 0
    keeper_votes: int = 0
    llm_for_wrecker: int = 0


def vote_views(record: dict) -> dict[int, dict[str, View]]:
    """Per meeting, the first vote view each seat was shown; a retry repeats it."""
    views: dict[int, dict[str, View]] = {}
    for turn in record.get("turns", []):
        if turn["phase"] == "vote":
            seats = views.setdefault(turn["meeting"], {})
            seats.setdefault(turn["seat"], View.model_validate(turn["view"]))
    return views


def revote(
    state: GameState,
    meeting: Meeting,
    views: dict[str, View],
    keeper_vote: Callable[[str, View], str],
) -> str | None:
    """Who goes ashore if the keepers vote by `keeper_vote` and the wrecker as it did."""
    votes = []
    for vote in meeting.votes:
        if vote.seat == state.wrecker:
            votes.append(vote)
        else:
            choice = keeper_vote(vote.seat, views[vote.seat])
            votes.append(Vote(seat=vote.seat, choice=choice))
    return tally(votes)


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
        chosen = dict(zip(keepers, choices, strict=True))
        ejected = revote(
            state, meeting, views, lambda seat, view, chosen=chosen: chosen[seat]
        )
        ashore[_who(state, ejected)] += 1
    combinations = sum(ashore.values())
    return ashore["wrecker"] / combinations, ashore["keeper"] / combinations


def meeting_results(
    record: dict, state: GameState
) -> tuple[list[MeetingResult], list[str]]:
    """Every meeting re-voted, and a note for each meeting left out.

    A meeting is left out when a keeper who voted in it has no recorded vote
    view. Keeping that keeper's LLM vote would put LLM votes inside the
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
        refuters = sorted(
            {
                keeper
                for c in checks
                if c.meeting == meeting.number and c.is_wrecker
                for keeper in c.refuted_by
            }
        )
        detective = {
            seat: DetectivePlayer().take_turn(view)["vote"]
            for seat, view in views.items()
        }
        # A scripted player needs a board only to move; its vote reads the
        # view alone, so evaluate never has to find the map file.
        scripted = {
            seat: ScriptedPlayer(seat, state.seed, None).take_turn(view)["vote"]
            for seat, view in views.items()
        }
        recorded = {vote.seat: vote.choice for vote in meeting.votes}
        keepers = [seat for seat in recorded if seat != state.wrecker]
        random_wrecker, random_keeper = random_odds(state, meeting, views)
        skipped = revote(state, meeting, views, lambda seat, view: "skip")
        results.append(
            MeetingResult(
                seed=state.seed,
                meeting=meeting.number,
                knowable=bool(refuters),
                llm=_who(state, meeting.ejected),
                detective=_who(
                    state,
                    revote(
                        state,
                        meeting,
                        views,
                        lambda seat, view, chosen=detective: chosen[seat],
                    ),
                ),
                scripted_rule=_who(
                    state,
                    revote(
                        state,
                        meeting,
                        views,
                        lambda seat, view, chosen=scripted: chosen[seat],
                    ),
                ),
                random_wrecker=random_wrecker,
                random_keeper=random_keeper,
                always_skip=_who(state, skipped),
                refuters=refuters,
                llm_refuter_votes=sum(
                    recorded.get(k) == state.wrecker for k in refuters
                ),
                detective_refuter_votes=sum(
                    detective.get(k) == state.wrecker for k in refuters
                ),
                keeper_votes=len(keepers),
                llm_for_wrecker=sum(recorded[k] == state.wrecker for k in keepers),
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


def _rate(results: list[MeetingResult], side: str, outcome: str) -> str:
    if side == "random":
        field = "random_wrecker" if outcome == "wrecker" else "random_keeper"
        expected = sum(getattr(r, field) for r in results)
        return f"{expected:.1f} of {len(results)}"
    hits = sum(getattr(r, side) == outcome for r in results)
    return f"{hits} of {len(results)}"


def _without_a_disproof(results: list[MeetingResult]) -> tuple[int, int]:
    """LLM votes for the wrecker, and seats, among keepers holding no disproof."""
    seats = sum(r.keeper_votes - len(r.refuters) for r in results)
    votes = sum(r.llm_for_wrecker - r.llm_refuter_votes for r in results)
    return votes, seats


def evaluate_text(results: list[MeetingResult], games: int) -> str:
    knowable = [r for r in results if r.knowable]
    unknowable = [r for r in results if not r.knowable]
    counts = f"{len(knowable)} knowable, {len(unknowable)} not"
    lines = [
        f"Meetings re-voted: {len(results)} from {games} games; {counts}.",
        "",
        "Wrecker sent ashore (all / knowable / not knowable), then a keeper sent ashore:",
    ]
    for side, label in (
        ("llm", "LLM"),
        ("detective", "detective"),
        ("scripted_rule", "scripted rule"),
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
    llm_holding = sum(r.llm_refuter_votes for r in results)
    lines.append("")
    lines.append(
        "Keepers holding a disproof who voted for the wrecker: "
        f"LLM {llm_holding} of {holding}, "
        f"detective {sum(r.detective_refuter_votes for r in results)} of {holding}."
    )
    # The rate without a disproof is what the rate with one has to beat
    # before the LLM can be said to have used it. Split by meeting, because in
    # a meeting nobody could decide by evidence the keepers may still find the
    # wrecker some other way, and pooling the two kinds hides that.
    in_votes, in_seats = _without_a_disproof(knowable)
    out_votes, out_seats = _without_a_disproof(unknowable)
    lines.append(
        "LLM keepers with no disproof who voted for the wrecker: "
        f"{in_votes + out_votes} of {in_seats + out_seats}; "
        f"{in_votes} of {in_seats} in knowable meetings, "
        f"{out_votes} of {out_seats} in the rest."
    )
    only_llm = sum(r.llm == "wrecker" and r.detective != "wrecker" for r in knowable)
    only_detective = sum(
        r.detective == "wrecker" and r.llm != "wrecker" for r in knowable
    )
    lines.append(
        "Knowable meetings where only one table sent the wrecker ashore: "
        f"only LLM {only_llm}, only detective {only_detective}, "
        f"McNemar p = {mcnemar_p(only_llm, only_detective):.3f}."
    )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="Re-vote recorded meetings with detective and random keepers."
    )
    parser.add_argument("transcripts", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        loaded, notes = load_games(args.transcripts)
    except TranscriptError as error:
        raise SystemExit(str(error)) from None
    results, games, skipped, left_out = [], 0, [], []
    for path, record, state in loaded:
        # load_games refused any format 2 file with meetings and no turns, so
        # a game with meetings and no turns here was saved before format 2.
        if state.meetings and not record.get("turns"):
            skipped.append(path.name)
            continue
        games += 1
        revoted, missing = meeting_results(record, state)
        results.extend(revoted)
        left_out.extend(missing)
    if skipped:
        notes.append(f"Skipped, saved before turns were kept: {', '.join(skipped)}.")
    notes += [f"Left out of the re-vote: {note}." for note in left_out]
    if notes:
        print("\n".join(notes) + "\n")
    print(evaluate_text(results, games))
