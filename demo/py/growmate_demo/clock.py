"""Simulated time for the brain.

The brain's timeouts and waits read ``time.monotonic()``. In the demo, time
only passes when the simulation is stepped, so pausing the page or running it
at 4x never looks like a stuck robot.
"""

from __future__ import annotations

import sys
import time

_real_time = time


class SimClock:
    """Stands in for the ``time`` module inside ``growmate_pi``.

    Starts well above zero: the brain uses a last-poll time of 0 to mean
    "never", which only works if the clock is already past the poll interval.
    """

    def __init__(self, start: float = 1000.0):
        self.now = float(start)
        self._epoch = _real_time.time() - self.now

    def advance(self, dt: float) -> None:
        self.now += dt

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self._epoch + self.now

    def sleep(self, seconds: float) -> None:
        # Nothing would step the robot meanwhile, so a wait loop would hang.
        raise RuntimeError("the demo cannot sleep; it is stepped from outside")

    def install(self) -> None:
        """Swap ``time`` for this clock in every brain module loaded so far.

        Only the brain's own names change. The real ``time`` module is left
        alone because the browser's event loop uses it.
        """
        for name, module in list(sys.modules.items()):
            if name.startswith("growmate_pi") and module is not None:
                for attr, value in list(vars(module).items()):
                    if value is _real_time or isinstance(value, SimClock):
                        setattr(module, attr, self)
