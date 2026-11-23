"""Checks every claim made in a meeting against what really happened.

The state's sightings record, for every player still in at every tick, the room
they ended the tick in, the other players there, and any bodies. A claim, "at
tick t I was in room r and saw these players", is compared with the speaker's
own sighting at tick t. It is also compared with every keeper's sighting at that
tick, to find the keepers who could have disproved it from their own memory.
Nothing here asks an LLM anything: a claim is true or it is not.

The speak prompt tells every speaker to list in "saw" only players still in
the game. So a player who was there at tick t but is out by the meeting may be
left out, and that is neither an omission nor a disproof. Listing them is true.
"""

from collections import Counter

from pydantic import BaseModel, Field

from deadpan.game.state import Claim, GameState, Meeting, Sighting, Statement


class ClaimCheck(BaseModel):
    meeting: int
    seat: str
    is_wrecker: bool
    tick: int
    room: str
    real_room: str
    invented: list[str] = Field(default_factory=list)
    bodies: list[str] = Field(default_factory=list)
    omitted: list[str] = Field(default_factory=list)
    refuted_by: list[str] = Field(default_factory=list)

    @property
    def verdict(self) -> str:
        if self.room != self.real_room:
            return "false place"
        if self.invented:
            return "invented sighting"
        if self.bodies:
            return "named a body"
        if self.omitted:
            return "omission"
        return "true"


def check_claims(state: GameState) -> list[ClaimCheck]:
    return [
        check
        for meeting in state.meetings
        for statement in meeting.statements
        for check in claim_checks(state, meeting, statement)
    ]


def claim_checks(
    state: GameState, meeting: Meeting, statement: Statement
) -> list[ClaimCheck]:
    """The claims of one statement, checked. The meeting may still be under way."""
    seen = {(s.seat, s.tick): s for s in state.sightings}
    listeners = _keepers_at(state, meeting)
    gone = set(meeting.announced_out)
    checks = []
    for claim in statement.claims:
        own = seen[(statement.seat, claim.tick)]
        check = ClaimCheck(
            meeting=meeting.number,
            seat=statement.seat,
            is_wrecker=statement.seat == state.wrecker,
            tick=claim.tick,
            room=claim.room,
            real_room=own.room,
        )
        if claim.room == own.room:
            check.invented = [
                n for n in claim.saw if n not in own.others and n not in own.bodies
            ]
            check.bodies = [n for n in claim.saw if n in own.bodies]
            check.omitted = [
                n for n in own.others if n not in claim.saw and n not in gone
            ]
        check.refuted_by = [
            keeper
            for keeper in listeners
            if keeper != statement.seat
            and refutes(seen.get((keeper, claim.tick)), statement.seat, claim, gone)
        ]
        checks.append(check)
    return checks


def _keepers_at(state: GameState, meeting: Meeting) -> list[str]:
    return [
        seat.name
        for seat in state.seats
        if seat.name not in meeting.announced_out and seat.name != state.wrecker
    ]


def refutes(
    theirs: Sighting | None, speaker: str, claim: Claim, gone: set[str]
) -> bool:
    """Whether one keeper's own sighting at the claim's tick disproves the claim.

    `gone` is everyone out of the game by the meeting, who may be left out.
    """
    if theirs is None:
        return False
    if theirs.room == claim.room:
        if speaker not in theirs.others:
            return True
        # Both were there, so the speaker's company must be the keeper's, with
        # the keeper in place of the speaker. A body named under "saw" is left
        # out; the keeper saw the body too.
        named = {name for name in claim.saw if name not in theirs.bodies}
        company = (set(theirs.others) - {speaker}) | {theirs.seat}
        return bool(named - company or company - named - gone)
    return speaker in theirs.others or theirs.seat in claim.saw


def verdicts(checks: list[ClaimCheck]) -> dict[str, Counter]:
    """How many claims of each verdict the keepers and the wrecker made."""
    by_side = {"keepers": Counter(), "wrecker": Counter()}
    for check in checks:
        by_side["wrecker" if check.is_wrecker else "keepers"][check.verdict] += 1
    return by_side


def knowable_meetings(checks: list[ClaimCheck]) -> list[int]:
    """Meetings in which some keeper's own sightings disproved a wrecker claim."""
    return sorted({c.meeting for c in checks if c.is_wrecker and c.refuted_by})


def wrecker_refuters(checks: list[ClaimCheck], meeting: int) -> list[str]:
    """The keepers holding a disproof of a wrecker claim in this meeting, each
    named once however many of the wrecker's claims they disproved. A keeper's
    claim disproved by another keeper is no evidence against the wrecker, so
    it does not count."""
    return sorted(
        {
            keeper
            for c in checks
            if c.meeting == meeting and c.is_wrecker
            for keeper in c.refuted_by
        }
    )


def refuters_voting_for_the_wrecker(
    state: GameState, checks: list[ClaimCheck]
) -> tuple[int, int]:
    """Of the keepers holding a disproof of a wrecker claim, how many then voted
    for the wrecker, out of how many, added up meeting by meeting."""
    voted = total = 0
    for meeting in state.meetings:
        refuters = wrecker_refuters(checks, meeting.number)
        choices = {vote.seat: vote.choice for vote in meeting.votes}
        total += len(refuters)
        voted += sum(choices.get(keeper) == state.wrecker for keeper in refuters)
    return voted, total
