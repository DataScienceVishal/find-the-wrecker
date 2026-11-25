import itertools
import random
from collections import Counter

import pytest
from helpers import NAMES, SMALL_BOARD, at, make_state

from deadpan.game.rules import (
    deal,
    end_meeting,
    resolve_tick,
    speaking_order,
    start_meeting,
    tally,
)
from deadpan.game.state import GameConfig, Meeting, Vote


def choose(state, **chosen):
    """Every player still in waits, except the ones given an action here."""
    return {name: chosen.get(name, {"do": "wait"}) for name in state.still_in()}


def strike(target):
    return {"do": "eliminate", "target": target}


def move(room):
    return {"do": "move", "to": room}


def sighting_of(state, name):
    return next(s for s in reversed(state.sightings) if s.seat == name)


# The deal


def test_the_same_seed_deals_the_same_game():
    assert deal(7, GameConfig(), SMALL_BOARD) == deal(7, GameConfig(), SMALL_BOARD)


def test_a_deal_has_one_wrecker_and_the_right_number_of_jobs():
    state = deal(7, GameConfig(), SMALL_BOARD)
    wreckers = [seat.name for seat in state.seats if seat.role == "wrecker"]
    assert wreckers == [state.wrecker]
    assert state.wrecker not in state.jobs
    assert len(state.cover) == state.config.jobs_per_keeper
    for name in NAMES:
        if name != state.wrecker:
            ids = [progress.job for progress in state.jobs[name]]
            assert len(set(ids)) == state.config.jobs_per_keeper


def test_everyone_starts_in_the_start_room_at_tick_0():
    state = deal(7, GameConfig(), SMALL_BOARD)
    assert set(state.positions.values()) == {"Hall"}
    assert state.tick == 0
    assert state.ready_at == GameConfig().first_strike


def test_every_seat_is_the_wrecker_for_some_seed():
    wreckers = {deal(seed, GameConfig(), SMALL_BOARD).wrecker for seed in range(200)}
    assert wreckers == set(NAMES)


def test_dealing_never_touches_the_global_random():
    before = random.getstate()
    deal(7, GameConfig(), SMALL_BOARD)
    assert random.getstate() == before


def seated(state):
    return [seat.name for seat in state.seats]


def test_without_a_shuffle_the_seats_follow_the_listed_names():
    assert seated(deal(101, GameConfig(), SMALL_BOARD)) == NAMES


def test_a_shuffled_seat_order_is_fixed_by_the_seed():
    config = GameConfig(shuffle_names=True)
    order = seated(deal(101, config, SMALL_BOARD))
    assert order == seated(deal(101, config, SMALL_BOARD))
    assert order != NAMES
    assert sorted(order) == sorted(NAMES)


def test_a_shuffle_moves_the_names_and_leaves_every_draw_where_it_was():
    # The wrecker and the jobs are drawn for places in the seat order, so the
    # same place is the wrecker and holds the same jobs, under another name.
    fixed = deal(101, GameConfig(), SMALL_BOARD)
    shuffled = deal(101, GameConfig(shuffle_names=True), SMALL_BOARD)
    assert seated(shuffled) != seated(fixed)
    place = seated(fixed).index(fixed.wrecker)
    assert seated(shuffled).index(shuffled.wrecker) == place
    for before, after in zip(seated(fixed), seated(shuffled), strict=True):
        assert fixed.jobs.get(before) == shuffled.jobs.get(after)
    assert fixed.cover == shuffled.cover


def one_block():
    # 102 is 17 times 6, so seeds 102 to 107 are the six rows of one block.
    config = GameConfig(shuffle_names=True)
    return [seated(deal(seed, config, SMALL_BOARD)) for seed in range(102, 108)]


def test_the_seeds_of_one_block_seat_every_name_once_in_every_place():
    orders = one_block()
    for place in range(len(NAMES)):
        assert sorted(order[place] for order in orders) == sorted(NAMES)


def test_the_seeds_of_one_block_seat_each_name_straight_after_each_other_once():
    pairs = Counter(
        (a, b) for order in one_block() for a, b in itertools.pairwise(order)
    )
    assert len(pairs) == len(NAMES) * (len(NAMES) - 1)
    assert set(pairs.values()) == {1}


def seeds_101_to_160():
    config = GameConfig(shuffle_names=True)
    return [deal(seed, config, SMALL_BOARD) for seed in range(101, 161)]


def test_over_seeds_101_to_160_each_name_sits_straight_after_each_other_9_to_11_times():
    pairs = Counter(
        pair
        for state in seeds_101_to_160()
        for pair in itertools.pairwise(seated(state))
    )
    assert len(pairs) == len(NAMES) * (len(NAMES) - 1)
    assert 9 <= min(pairs.values()) <= max(pairs.values()) <= 11


def test_over_seeds_101_to_160_counting_the_wrap_each_name_follows_each_other_9_to_15_times():
    # The speaking order wraps from the last place to the first. Without the
    # shuffle for each block, the wrapped pairs repeat and some come up 20 times.
    pairs = Counter()
    for state in seeds_101_to_160():
        order = seated(state)
        pairs.update(zip(order, order[1:] + order[:1], strict=True))
    assert len(pairs) == len(NAMES) * (len(NAMES) - 1)
    assert 9 <= min(pairs.values()) <= max(pairs.values()) <= 15


def test_over_seeds_101_to_160_each_name_takes_each_place_9_to_11_times():
    times = Counter(
        (name, place)
        for state in seeds_101_to_160()
        for place, name in enumerate(seated(state))
    )
    assert len(times) == len(NAMES) ** 2
    assert 9 <= min(times.values()) <= max(times.values()) <= 11


def test_over_seeds_101_to_160_dev_is_the_wrecker_14_times_and_cleo_5():
    # The wrecker is drawn for a place, so the shuffle does not even out how
    # often each name is the wrecker.
    wreckers = Counter(state.wrecker for state in seeds_101_to_160())
    assert wreckers == {
        "Ada": 9,
        "Bram": 7,
        "Cleo": 5,
        "Dev": 14,
        "Esme": 13,
        "Finn": 12,
    }


# A tick


def test_a_strike_happens_before_the_target_can_move():
    state = make_state(tick=3, positions=at(Ada="Store", Bram="Store"))
    resolve_tick(
        state, SMALL_BOARD, choose(state, Bram=strike("Ada"), Ada=move("Hall"))
    )
    assert state.out == {"Ada": "taken"}
    assert state.bodies == {"Store": ["Ada"]}
    assert state.positions["Ada"] == "Store"
    assert "Ada" not in [entry.seat for entry in state.trail]
    assert state.pending is None


def test_a_witness_reports_the_strike():
    state = make_state(tick=3, positions=at(Ada="Store", Bram="Store", Cleo="Store"))
    resolve_tick(state, SMALL_BOARD, choose(state, Bram=strike("Ada")))
    assert state.strikes[0].witnesses == ["Cleo"]
    assert state.pending.cause == "body"
    assert state.pending.called_by == "Cleo"
    assert (state.pending.body, state.pending.body_room) == ("Ada", "Store")


def test_walking_in_on_a_strike_finds_the_body_and_the_wrecker():
    state = make_state(tick=3, positions=at(Ada="Store", Bram="Store"))
    resolve_tick(
        state, SMALL_BOARD, choose(state, Bram=strike("Ada"), Cleo=move("Store"))
    )
    assert state.strikes[0].witnesses == []
    seen = sighting_of(state, "Cleo")
    assert (seen.room, seen.others, seen.bodies) == ("Store", ["Bram"], ["Ada"])
    assert state.pending.called_by == "Cleo"


def test_two_players_who_swap_rooms_do_not_meet():
    state = make_state(positions=at(Dev="Store"))
    resolve_tick(state, SMALL_BOARD, choose(state, Ada=move("Store"), Dev=move("Hall")))
    assert "Dev" not in sighting_of(state, "Ada").others
    assert "Ada" not in sighting_of(state, "Dev").others


def test_work_on_a_two_tick_job_keeps_its_progress_between_visits():
    state = make_state(positions=at(Ada="Tower"))
    lamp = state.jobs["Ada"][2]
    resolve_tick(state, SMALL_BOARD, choose(state, Ada={"do": "work"}))
    assert (lamp.done, lamp.finished) == (1, False)
    resolve_tick(state, SMALL_BOARD, choose(state, Ada=move("Store")))
    resolve_tick(state, SMALL_BOARD, choose(state, Ada=move("Tower")))
    resolve_tick(state, SMALL_BOARD, choose(state, Ada={"do": "work"}))
    assert lamp.finished


def test_ringing_the_bell_calls_a_meeting():
    state = make_state()
    resolve_tick(state, SMALL_BOARD, choose(state, Ada={"do": "ring"}))
    assert state.pending.cause == "bell"
    assert state.pending.called_by == "Ada"
    assert state.bells_rung == ["Ada"]


def test_a_body_report_wins_over_a_bell_in_the_same_tick():
    state = make_state(tick=3, positions=at(Bram="Store", Dev="Store", Cleo="Tower"))
    resolve_tick(
        state,
        SMALL_BOARD,
        choose(state, Bram=strike("Dev"), Cleo=move("Store"), Ada={"do": "ring"}),
    )
    assert state.pending.cause == "body"
    assert state.bells_rung == ["Ada"]


def test_the_win_check_comes_before_any_meeting():
    out = {"Dev": "taken", "Esme": "taken", "Finn": "taken"}
    state = make_state(
        tick=3, out=out, positions=at(Ada="Store", Bram="Store", Cleo="Store")
    )
    resolve_tick(state, SMALL_BOARD, choose(state, Bram=strike("Ada")))
    assert (state.winner, state.reason) == ("wrecker", "parity")
    assert state.pending is None


def finish_every_job_except(state, name, job):
    for keeper, jobs in state.jobs.items():
        for progress in jobs:
            if (keeper, progress.job) != (name, job):
                progress.done = progress.needed


def test_the_keepers_win_when_the_last_job_is_done():
    state = make_state()
    finish_every_job_except(state, "Ada", "sweep")
    resolve_tick(state, SMALL_BOARD, choose(state, Ada={"do": "work"}))
    assert (state.winner, state.reason) == ("keepers", "jobs")


def test_the_keepers_win_at_dawn():
    state = make_state(tick=39)
    resolve_tick(state, SMALL_BOARD, choose(state))
    assert (state.tick, state.winner, state.reason) == (40, "keepers", "dawn")


def test_parity_beats_the_last_job_in_the_same_tick():
    out = {"Dev": "taken", "Esme": "taken", "Finn": "taken"}
    state = make_state(
        tick=3, out=out, positions=at(Ada="Store", Bram="Store", Cleo="Dock")
    )
    finish_every_job_except(state, "Cleo", "rope")
    resolve_tick(
        state, SMALL_BOARD, choose(state, Bram=strike("Ada"), Cleo={"do": "work"})
    )
    assert (state.winner, state.reason) == ("wrecker", "parity")


def test_a_strike_starts_the_wait_for_the_next_one():
    state = make_state(tick=3, positions=at(Ada="Store", Bram="Store"))
    resolve_tick(state, SMALL_BOARD, choose(state, Bram=strike("Ada")))
    assert state.ready_at == 4 + GameConfig().cooldown


# Meetings and the vote


@pytest.mark.parametrize(
    ("choices", "expected"),
    [
        (["Bram"] * 3 + ["Cleo"] * 2 + ["skip"], "Bram"),
        (["Bram"] * 2 + ["Cleo"] * 2 + ["skip"], None),
        (["skip"] * 3 + ["Bram"] * 2, None),
        (["Bram"] * 2 + ["skip"] * 2, None),
        ([], None),
    ],
)
def test_tally(choices, expected):
    votes = [Vote(seat=NAMES[i % 6], choice=choice) for i, choice in enumerate(choices)]
    assert tally(votes) == expected


def test_the_caller_speaks_first_and_players_out_are_skipped():
    state = make_state(
        out={"Dev": "taken"},
        pending=Meeting(number=1, tick=5, called_by="Cleo", cause="bell"),
    )
    assert speaking_order(state) == ["Cleo", "Esme", "Finn", "Ada", "Bram"]


def test_a_meeting_announces_a_strike_nobody_found():
    state = make_state(
        out={"Dev": "taken"},
        bodies={"Tower": ["Dev"]},
        pending=Meeting(number=1, tick=5, called_by="Ada", cause="bell"),
    )
    start_meeting(state)
    assert state.pending.announced_out == ["Dev"]
    assert state.bodies == {}


def meeting_with_votes(state, choices):
    state.pending = Meeting(
        number=1,
        tick=state.tick,
        called_by="Ada",
        cause="bell",
        votes=[Vote(seat=name, choice=choices[name]) for name in state.still_in()],
    )


def test_sending_the_wrecker_ashore_wins_for_the_keepers():
    state = make_state(tick=6)
    meeting_with_votes(state, {name: "Bram" for name in NAMES} | {"Bram": "Ada"})
    end_meeting(state, SMALL_BOARD)
    assert (state.winner, state.reason) == ("keepers", "sent ashore")
    assert state.meetings[-1].ejected_role == "wrecker"


def test_sending_a_keeper_ashore_and_playing_on():
    state = make_state(tick=6, positions=at(Ada="Dock", Bram="Tower"))
    meeting_with_votes(state, {name: "Cleo" for name in NAMES} | {"Cleo": "skip"})
    end_meeting(state, SMALL_BOARD)
    assert state.out == {"Cleo": "ejected"}
    assert state.meetings[-1].ejected_role == "keeper"
    assert state.winner is None
    assert state.pending is None
    assert {state.positions[name] for name in state.still_in()} == {"Hall"}
    assert state.ready_at == 6 + GameConfig().cooldown


def test_sending_a_keeper_ashore_can_leave_the_wrecker_winning():
    out = {"Dev": "taken", "Esme": "taken", "Finn": "taken"}
    state = make_state(tick=6, out=out)
    meeting_with_votes(state, {"Ada": "Cleo", "Bram": "Cleo", "Cleo": "Bram"})
    end_meeting(state, SMALL_BOARD)
    assert (state.winner, state.reason) == ("wrecker", "parity")
