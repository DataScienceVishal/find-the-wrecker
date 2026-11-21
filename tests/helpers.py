SMALL_MAP = {
    "name": "test-line",
    "start": "Hall",
    "rooms": {
        "Tower": ["Store"],
        "Store": ["Tower", "Hall"],
        "Hall": ["Store", "Dock"],
        "Dock": ["Hall"],
    },
    "jobs": [
        {"id": "sweep", "label": "sweep the floor", "room": "Hall", "ticks": 1},
        {"id": "count", "label": "count the stores", "room": "Store", "ticks": 1},
        {"id": "lamp", "label": "light the lamp", "room": "Tower", "ticks": 2},
        {"id": "rope", "label": "coil the rope", "room": "Dock", "ticks": 1},
    ],
}

SQUARE_MAP = {
    "name": "test-square",
    "start": "A",
    "rooms": {"A": ["B", "C"], "B": ["A", "D"], "C": ["A", "D"], "D": ["B", "C"]},
    "jobs": [{"id": "a1", "label": "a job", "room": "A", "ticks": 1}],
}
