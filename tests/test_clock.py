"""Unit tests for server-authoritative monotonic ChessClock."""

import time

from app.clock import ChessClock


def test_first_move_clock_mode_and_increment():
    clk = ChessClock(initial_ms=60_000, increment_ms=2_000, untimed=False)
    assert clk.running is False

    # First move by white starts black's clock and keeps white at initial_ms
    res1 = clk.commit_move("white", start_if_idle=True)
    assert res1.timed_out is False
    assert clk.running is True
    assert clk.active_side == "black"
    assert clk.white_ms == 60_000

    time.sleep(0.05)
    res2 = clk.commit_move("black", start_if_idle=True)
    assert res2.timed_out is False
    assert res2.elapsed_ms >= 30
    assert clk.active_side == "white"
    assert clk.black_ms < 62_000


def test_clock_timeout_flagging():
    clk = ChessClock(initial_ms=40, increment_ms=0, untimed=False)
    clk.start("white")
    time.sleep(0.06)
    assert clk.is_flagged() == "white"
    res = clk.commit_move("white")
    assert res.timed_out is True
    assert clk.white_ms == 0
