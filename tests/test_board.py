import copy
import json
from pathlib import Path

import pytest
from helpers import SMALL_MAP, SQUARE_MAP

from deadpan.game.board import exits, load_board, parse_board, path

MY_MAP = Path(__file__).parent.parent / "data" / "maps" / "island.json"


def test_path_along_the_line():
    board = parse_board(SMALL_MAP)
    assert path(board, "Hall", "Tower") == ["Hall", "Store", "Tower"]


def test_one_way_exit_is_rejected():
    raw = copy.deepcopy(SMALL_MAP)
    raw["rooms"]["Store"] = ["Tower"]
    with pytest.raises(ValueError, match="one-way"):
        parse_board(raw)


def test_unreachable_room_is_rejected():
    raw = copy.deepcopy(SMALL_MAP)
    raw["rooms"]["Island"] = []
    with pytest.raises(ValueError, match="reached"):
        parse_board(raw)


def test_job_in_unknown_room_is_rejected():
    raw = copy.deepcopy(SMALL_MAP)
    raw["jobs"][0]["room"] = "Attic"
    with pytest.raises(ValueError, match="unknown room"):
        parse_board(raw)


def test_duplicate_job_id_is_rejected():
    raw = copy.deepcopy(SMALL_MAP)
    raw["jobs"].append(dict(raw["jobs"][0]))
    with pytest.raises(ValueError, match="duplicate"):
        parse_board(raw)


def test_job_ticks_must_be_1_or_2():
    raw = copy.deepcopy(SMALL_MAP)
    raw["jobs"][0]["ticks"] = 3
    with pytest.raises(ValueError, match="ticks"):
        parse_board(raw)


def test_path_across_the_start():
    board = parse_board(SMALL_MAP)
    assert path(board, "Dock", "Tower") == ["Dock", "Hall", "Store", "Tower"]


def test_path_to_the_same_room():
    board = parse_board(SMALL_MAP)
    assert path(board, "Hall", "Hall") == ["Hall"]


def test_tie_goes_to_the_name_that_sorts_first():
    board = parse_board(SQUARE_MAP)
    assert path(board, "A", "D") == ["A", "B", "D"]


def test_exits_are_sorted():
    board = parse_board(SMALL_MAP)
    assert exits(board, "Hall") == ["Dock", "Store"]


def test_unknown_exit_is_rejected():
    raw = copy.deepcopy(SMALL_MAP)
    raw["rooms"]["Dock"] = ["Hall", "Attic"]
    with pytest.raises(ValueError, match="unknown room"):
        parse_board(raw)


def test_room_listing_itself_is_rejected():
    raw = copy.deepcopy(SMALL_MAP)
    raw["rooms"]["Hall"].append("Hall")
    with pytest.raises(ValueError, match="itself"):
        parse_board(raw)


def test_missing_start_is_rejected():
    raw = copy.deepcopy(SMALL_MAP)
    raw["start"] = "Attic"
    with pytest.raises(ValueError, match="start"):
        parse_board(raw)


def test_load_board_reads_a_file(tmp_path):
    map_file = tmp_path / "map.json"
    map_file.write_text(json.dumps(SMALL_MAP))
    assert load_board(map_file) == parse_board(SMALL_MAP)


def test_my_map_is_playable():
    board = load_board(MY_MAP)
    assert 8 <= len(board.rooms) <= 10
    assert len(board.jobs) >= 9
    assert all(len(room_exits) <= 4 for room_exits in board.rooms.values())
