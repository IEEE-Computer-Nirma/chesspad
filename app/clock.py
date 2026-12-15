"""Server-authoritative monotonic chess clock."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal, Optional

from app.models import ClockSnapshot


@dataclass
class ClockMoveResult:
    timed_out: bool
    elapsed_ms: int
    clock_after_ms: Optional[int]


class ChessClock:
    """Tracks remaining time for both players using time.monotonic()."""

    def __init__(
        self,
        initial_ms: int,
        increment_ms: int,
        untimed: bool = False,
    ) -> None:
        self.untimed = untimed
        self.initial_ms = 0 if untimed else initial_ms
        self.increment_ms = 0 if untimed else increment_ms
        self.white_ms = self.initial_ms
        self.black_ms = self.initial_ms
        self.running = False
        self.active_side: Optional[Literal["white", "black"]] = None
        self._last_tick: Optional[float] = None

    @staticmethod
    def _now_sec() -> float:
        return time.monotonic()

    @staticmethod
    def _now_ms() -> int:
        return int(time.monotonic() * 1000)

    def _current_remaining(self, side: Literal["white", "black"], now: float) -> int:
        base = self.white_ms if side == "white" else self.black_ms
        if self.untimed or not self.running or self.active_side != side or self._last_tick is None:
            return base
        elapsed = int((now - self._last_tick) * 1000)
        return max(0, base - max(0, elapsed))

    def start(self, side: Literal["white", "black"]) -> None:
        if self.untimed:
            return
        self.running = True
        self.active_side = side
        self._last_tick = self._now_sec()

    def stop(self) -> None:
        if self.untimed:
            self.running = False
            self.active_side = None
            self._last_tick = None
            return
        now = self._now_sec()
        if self.running and self.active_side is not None:
            rem = self._current_remaining(self.active_side, now)
            if self.active_side == "white":
                self.white_ms = rem
            else:
                self.black_ms = rem
        self.running = False
        self.active_side = None
        self._last_tick = None

    def commit_move(self, side: Literal["white", "black"], start_if_idle: bool = False) -> ClockMoveResult:
        if self.untimed:
            return ClockMoveResult(timed_out=False, elapsed_ms=0, clock_after_ms=None)

        now = self._now_sec()
        opponent: Literal["white", "black"] = "black" if side == "white" else "white"

        if not self.running:
            elapsed_ms = 0
            if start_if_idle:
                # First move in 'first_move' mode: no time deducted from mover, opponent's clock starts
                if side == "white":
                    self.white_ms += self.increment_ms
                    after_ms = self.white_ms
                else:
                    self.black_ms += self.increment_ms
                    after_ms = self.black_ms
                self.running = True
                self.active_side = opponent
                self._last_tick = now
                return ClockMoveResult(timed_out=False, elapsed_ms=0, clock_after_ms=after_ms)
            after_ms = self.white_ms if side == "white" else self.black_ms
            return ClockMoveResult(timed_out=False, elapsed_ms=0, clock_after_ms=after_ms)

        elapsed_ms = max(0, int((now - (self._last_tick or now)) * 1000))
        base = self.white_ms if side == "white" else self.black_ms
        remaining = base - elapsed_ms

        if remaining <= 0:
            if side == "white":
                self.white_ms = 0
            else:
                self.black_ms = 0
            self.running = False
            self.active_side = None
            self._last_tick = None
            return ClockMoveResult(timed_out=True, elapsed_ms=base, clock_after_ms=0)

        after_ms = remaining + self.increment_ms
        if side == "white":
            self.white_ms = after_ms
        else:
            self.black_ms = after_ms

        self.active_side = opponent
        self._last_tick = now
        return ClockMoveResult(timed_out=False, elapsed_ms=elapsed_ms, clock_after_ms=after_ms)

    def remaining_active_seconds(self) -> Optional[float]:
        if self.untimed or not self.running or self.active_side is None:
            return None
        rem_ms = self._current_remaining(self.active_side, self._now_sec())
        return max(0.0, rem_ms / 1000.0)

    def is_flagged(self) -> Optional[Literal["white", "black"]]:
        if self.untimed or not self.running or self.active_side is None:
            return None
        rem_ms = self._current_remaining(self.active_side, self._now_sec())
        if rem_ms <= 0:
            return self.active_side
        return None

    def snapshot(self) -> ClockSnapshot:
        now = self._now_sec()
        return ClockSnapshot(
            untimed=self.untimed,
            initial_ms=self.initial_ms,
            increment_ms=self.increment_ms,
            white_ms=self._current_remaining("white", now),
            black_ms=self._current_remaining("black", now),
            running=self.running,
            active_side=self.active_side,
            server_monotonic_ms=int(now * 1000),
        )
