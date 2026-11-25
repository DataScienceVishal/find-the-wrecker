from typing import Literal

from pydantic import BaseModel, Field


class Seat(BaseModel):
    name: str
    role: Literal["keeper", "wrecker"]


class JobProgress(BaseModel):
    job: str
    room: str
    needed: int
    done: int = 0

    @property
    def finished(self) -> bool:
        return self.done >= self.needed


class TrailEntry(BaseModel):
    tick: int
    seat: str
    action: Literal["move", "work", "wait", "ring", "eliminate"]
    room: str
    target: str = ""


class Strike(BaseModel):
    tick: int
    by: str
    target: str
    room: str
    witnesses: list[str] = Field(default_factory=list)


class Sighting(BaseModel):
    tick: int
    seat: str
    room: str
    others: list[str] = Field(default_factory=list)
    bodies: list[str] = Field(default_factory=list)


class Claim(BaseModel):
    tick: int
    room: str
    saw: list[str] = Field(default_factory=list)


class Statement(BaseModel):
    seat: str
    round: int
    claims: list[Claim] = Field(default_factory=list)
    suspect: str | None = None
    speech: str = ""
    fallback: bool = False


class Vote(BaseModel):
    seat: str
    choice: str
    reason: str = ""
    fallback: bool = False


class Meeting(BaseModel):
    number: int
    tick: int
    called_by: str
    cause: Literal["body", "bell"]
    body: str | None = None
    body_room: str | None = None
    announced_out: list[str] = Field(default_factory=list)
    statements: list[Statement] = Field(default_factory=list)
    votes: list[Vote] = Field(default_factory=list)
    ejected: str | None = None
    # Announced when the player goes ashore, and kept here so a later prompt
    # reads it from the public record rather than from the hidden roles.
    ejected_role: Literal["keeper", "wrecker"] | None = None


class Violation(BaseModel):
    seat: str
    phase: Literal["act", "speak", "vote"]
    tick: int
    raw: str
    reason: str
    fell_back: bool = False


class GameConfig(BaseModel):
    names: list[str] = Field(
        default_factory=lambda: ["Ada", "Bram", "Cleo", "Dev", "Esme", "Finn"]
    )
    # Left off, every game seats the names in the order above, as the pilot did,
    # so a name keeps one place in the seat order. That order is the order of
    # the players in every view, who among the keepers finding a body together
    # calls the meeting, and who speaks after the caller. The batch turns it on.
    shuffle_names: bool = False
    # Tuned on scripted players only (1ebd28f). With these settings, seeds 1
    # to 1,200 end with the wrecker sent ashore in 617, the jobs done in 528
    # and parity in 55. With 3 jobs, a first strike in tick 3 and 4 ticks
    # between strikes, the wrecker won none of seeds 1 to 200.
    jobs_per_keeper: int = 4
    first_strike: int = 2
    cooldown: int = 2
    dawn: int = 40
    discussion_rounds: int = 1
    map_path: str = "data/maps/island.json"


class GameState(BaseModel):
    seed: int = 0
    config: GameConfig = Field(default_factory=GameConfig)
    seats: list[Seat] = Field(default_factory=list)
    wrecker: str = ""
    jobs: dict[str, list[JobProgress]] = Field(default_factory=dict)
    cover: list[str] = Field(default_factory=list)
    # Ticks already played: an action chosen now happens in tick + 1.
    tick: int = 0
    positions: dict[str, str] = Field(default_factory=dict)
    # The truth, including players whose bodies nobody has found yet,
    # so a player's view must never be built from it directly.
    out: dict[str, Literal["taken", "ejected"]] = Field(default_factory=dict)
    bodies: dict[str, list[str]] = Field(default_factory=dict)
    # The first tick in which the wrecker may strike.
    ready_at: int = 0
    bells_rung: list[str] = Field(default_factory=list)
    trail: list[TrailEntry] = Field(default_factory=list)
    strikes: list[Strike] = Field(default_factory=list)
    sightings: list[Sighting] = Field(default_factory=list)
    meetings: list[Meeting] = Field(default_factory=list)
    violations: list[Violation] = Field(default_factory=list)
    # A meeting that has been called, or is being held. It moves into
    # `meetings` when it ends, so `meetings` holds finished meetings only.
    pending: Meeting | None = None
    winner: Literal["keepers", "wrecker"] | None = None
    reason: Literal["", "sent ashore", "jobs", "dawn", "parity"] = ""

    def still_in(self) -> list[str]:
        return [seat.name for seat in self.seats if seat.name not in self.out]

    def role_of(self, name: str) -> str:
        for seat in self.seats:
            if seat.name == name:
                return seat.role
        raise ValueError(f"{name} is not a player in this game.")

    def last_meeting_tick(self) -> int:
        return self.meetings[-1].tick if self.meetings else 0

    def unfinished_job(self, name: str, room: str) -> JobProgress | None:
        for progress in self.jobs.get(name, []):
            if progress.room == room and not progress.finished:
                return progress
        return None
