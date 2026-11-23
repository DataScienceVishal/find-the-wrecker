"""A rule-based keeper that votes only on evidence it holds.

It is the yardstick for the LLM keepers: both are shown the same recorded view,
so a gap between their votes comes from how each uses what it knows. It is only
ever asked for votes, when recorded meetings are re-voted offline. Its points
for a disproved claim come from truth.refutes, the rule that also decides which
keepers hold a disproof, so on those seats it is a ceiling, not a baseline.
"""

from collections import Counter

from deadpan.game.truth import refutes
from deadpan.game.views import View

WITNESSED = 3
DISPROVED_CLAIM = 2
LAST_WITH_THE_VICTIM = 1


class DetectivePlayer:
    """Scores every other player still in, and votes for the single top scorer.

    - WITNESSED points for a strike the detective saw them make since the last
      meeting.
    - DISPROVED_CLAIM points for each claim of theirs in this meeting that the
      detective's own sightings disprove, by the same test the claim checker uses.
    - LAST_WITH_THE_VICTIM points for being last seen with the victim: with the
      victim, alive, in the room where the body was found, at the latest tick
      that the detective's own sightings or anyone's claims show the victim there.

    It skips when nobody scores, or when the top score is shared.
    """

    def take_turn(self, view: View) -> dict:
        if view.phase == "vote":
            return {"vote": choose(view), "reason": ""}
        if view.phase == "speak":
            return {"claims": [], "suspect": None, "speech": ""}
        return {"do": "wait"}


def choose(view: View) -> str:
    meeting = view.meeting_now
    first, _ = view.claim_ticks()
    mine = {s.tick: s for s in view.seen}
    gone = set(view.known_out)
    score = Counter()
    # Fires only for a wrecker that strikes in company; the scripted one never does.
    for strike in view.witnessed:
        if strike.tick >= first:
            score[strike.by] += WITNESSED
    for statement in meeting.statements:
        if statement.seat == view.seat:
            continue
        for claim in statement.claims:
            if refutes(mine.get(claim.tick), statement.seat, claim, gone):
                score[statement.seat] += DISPROVED_CLAIM
    for name in last_with_the_victim(view):
        score[name] += LAST_WITH_THE_VICTIM

    candidates = [p for p in view.players if p != view.seat and p not in view.known_out]
    best = max((score[p] for p in candidates), default=0)
    top = [p for p in candidates if score[p] == best]
    return top[0] if best > 0 and len(top) == 1 else "skip"


def last_with_the_victim(view: View) -> set[str]:
    meeting = view.meeting_now
    victim, room = meeting.body, meeting.body_room
    if victim is None:
        return set()
    present: dict[int, set[str]] = {}
    for s in view.seen:
        if s.room == room and victim in s.others:
            present.setdefault(s.tick, set()).update({view.seat, *s.others})
    for statement in meeting.statements:
        for claim in statement.claims:
            if claim.room == room and victim in claim.saw:
                present.setdefault(claim.tick, set()).update(
                    {statement.seat, *claim.saw}
                )
    if not present:
        return set()
    return present[max(present)] - {victim, view.seat}
