import copy

import pytest
from helpers import SMALL_MAP

from deadpan.game.board import parse_board, path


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