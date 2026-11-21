import json
from collections import deque
from pathlib import Path

from pydantic import BaseModel


class Job(BaseModel):
    id: str
    label: str
    room: str
    ticks: int


class Board(BaseModel):
    name: str
    start: str
    rooms: dict[str, list[str]]
    jobs: list[Job]

def parse_board(raw: dict) -> Board:
    board = Board.model_validate(raw)

    if board.start not in board.rooms:
        raise ValueError(f"The start room {board.start} is not in the map.")

    for room, room_exits in board.rooms.items():
        for exit_room in room_exits:
            if exit_room == room:
                raise ValueError(f"{room} lists itself as an exit.")
            if exit_room not in board.rooms:
                raise ValueError(f"{room} has an exit to unknown room {exit_room}.")
            if room not in board.rooms[exit_room]:
                raise ValueError(f"The exit from {room} to {exit_room} is one-way.")
    reached = {board.start}
    queue = deque([board.start])

    reached = {board.start}          # 1
    queue = deque([board.start])     # 2
    while queue:                     # 3
        room = queue.popleft()       # 4
        for nxt in exits(board, room):   # 5
            if nxt not in reached:       # 6
                reached.add(nxt)         # 7
                queue.append(nxt)        # 8
    for room in board.rooms:             # 9
        if room not in reached:          # 10
            raise ValueError(f"{room} cannot be reached from {board.start}.")

    seen = set()
    for job in board.jobs:
        if job.room not in board.rooms:
            raise ValueError(f"Job {job.id} is in unknown room {job.room}.")
        if job.id in seen:
            raise ValueError(f"There is a duplicate job id: {job.id}.")
        seen.add(job.id)
        if job.ticks not in (1, 2):
            raise ValueError(f"Job {job.id} needs 1 or 2 ticks, not {job.ticks}.")
        
    return board

def load_board(path):
    text = Path(path).read_text()
    return parse_board(json.loads(text))

def exits(board, room):
    return sorted(board.rooms[room])

def path(board, a, b):
    if a == b:
        return [a]
    queue = deque([a])
    came_from = {a:None}
    while queue:
        room = queue.popleft()
        for nxt in exits(board, room):
            if nxt in came_from:
                continue
            came_from[nxt] = room
            if nxt == b:
                route = [b]
                while came_from[route[-1]] is not None:
                    route.append(came_from[route[-1]])
                return list(reversed(route))
            queue.append(nxt)
    raise ValueError(f"There is no route from {a} to {b}.")
    