"""`uv run evaluate`: re-vote recorded meetings with other keepers, and compare.

For every meeting in a transcript that kept its turns, each keeper's recorded
vote view is handed to a rule-based detective, and separately to random voters,
while the wrecker's own recorded vote stays as it was. No LLM is asked anything:
the three kinds of keeper are compared on exactly the evidence the LLM keepers
had.
"""

import argparse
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
from deadpan.players.scripted import RandomPlayer
from deadpan.review import load_transcript

RANDOM_DRAWS = 1_000


class MeetingResult(BaseModel):
    seed: int
    meeting: int
    knowable: bool
    llm: str
    detective: str
    random_wrecker: float
    random_keeper: float
    refuters: list[str] = Field(default_factory=list)
    llm_refuter_votes: int = 0
    detective_refuter_votes: int = 0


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
        if vote.seat == state.wrecker or vote.seat not in views:
            votes.append(vote)
        else:
            choice = keeper_vote(vote.seat, views[vote.seat])
            votes.append(Vote(seat=vote.seat, choice=choice))
    return tally(votes)


def _who(state: GameState, ejected: str | None) -> str:
    if ejected is None:
        return "nobody"
    return "wrecker" if ejected == state.wrecker else "keeper"


def meeting_results(record: dict, state: GameState) -> list[MeetingResult]:
    views_by_meeting = vote_views(record)
    checks = check_claims(state)
    results = []
    for meeting in state.meetings:
        views = views_by_meeting.get(meeting.number)
        if not views:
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
        recorded = {vote.seat: vote.choice for vote in meeting.votes}
        drawn = Counter()
        for draw in range(RANDOM_DRAWS):
            seed = f"{state.seed}-{meeting.number}-{draw}"
            ejected = revote(
                state,
                meeting,
                views,
                lambda seat, view, seed=seed: RandomPlayer(seat, seed).take_turn(view)[
                    "vote"
                ],
            )
            drawn[_who(state, ejected)] += 1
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
                random_wrecker=drawn["wrecker"] / RANDOM_DRAWS,
                random_keeper=drawn["keeper"] / RANDOM_DRAWS,
                refuters=refuters,
                llm_refuter_votes=sum(
                    recorded.get(k) == state.wrecker for k in refuters
                ),
                detective_refuter_votes=sum(
                    detective.get(k) == state.wrecker for k in refuters
                ),
            )
        )
    return results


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
        ("random", "random"),
    ):
        lines.append(
            f"  {label:<10} {_rate(results, side, 'wrecker'):>9} / "
            f"{_rate(knowable, side, 'wrecker'):>8} / {_rate(unknowable, side, 'wrecker'):>8}"
            f"   keeper: {_rate(results, side, 'keeper')}"
        )
    lines.append("  (random: expected counts over 1,000 draws a meeting)")
    holding = sum(len(r.refuters) for r in results)
    lines.append("")
    lines.append(
        "Keepers holding a disproof who voted for the wrecker: "
        f"LLM {sum(r.llm_refuter_votes for r in results)} of {holding}, "
        f"detective {sum(r.detective_refuter_votes for r in results)} of {holding}."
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
    results, games, skipped = [], 0, []
    for path in args.transcripts:
        record, state = load_transcript(path)
        if not record.get("turns"):
            skipped.append(path.name)
            continue
        games += 1
        results.extend(meeting_results(record, state))
    if skipped:
        print(f"Skipped, saved before turns were kept: {', '.join(skipped)}.\n")
    print(evaluate_text(results, games))
