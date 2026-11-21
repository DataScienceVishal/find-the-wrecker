from typing import Literal

from pydantic import BaseModel, Field


class Seat(BaseModel):
    name: str
    role: Literal["keeper", "wrecker"]
    kind: Literal["scripted", "agent", "human"] = "scripted"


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
