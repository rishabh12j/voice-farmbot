"""Time in the visitor's garden: weather, drying, growing and weeds.

The numbers are invented, so these tests pin the rules and the table in
season.py, not any real plant.

    python demo/tests/test_season.py
"""

from __future__ import annotations

import math
import sys

from _harness import GH1_MAP, run_tests
from test_garden import StillWorld, for_robot

from growmate_demo import season as rules
from growmate_demo.garden import KINDS, Garden
from growmate_demo.robot import VirtualFarmBot
from growmate_demo.season import DRY_BELOW, Season, droop

GROW_DAYS = {k: v.days for k, v in KINDS.items()}


class Plot:
    """A garden with one plant of each kind asked for, and no robot work."""

    def __init__(self, *kinds, moisture=0.9, name="empty", **settings):
        self.g = Garden.ready_made(name, GH1_MAP)
        for key, value in {"weather": "mild", **settings}.items():
            setattr(self.g, key, value)
        for i, kind in enumerate(kinds):
            self.g.add(kind, 400 + 400 * i, 600)
        self.robot = VirtualFarmBot(StillWorld(0, 0), for_robot(self.g))
        for i in self.g.plants:
            self.robot.moisture[i] = moisture
        self.s = Season(self.g, self.robot)

    def days(self, n: float, step: float = 0.01):
        """Let ``n`` days pass in frames of ``step`` seconds."""
        for _ in range(round(n * self.g.day_s / step)):
            self.s.advance(step)
        return self

    def moisture(self):
        return [round(m, 3) for m in self.robot.moisture.values()]

    def growth(self):
        return [round(p.growth, 3) for p in self.g.plants.values()]


def close(a, b, by=0.004):
    assert math.isclose(a, b, abs_tol=by), (a, b)


def test_loam_dries_by_a_fifth_a_day():
    thirst = KINDS["Mixed Pepper"].thirst
    assert thirst == 1.0
    close(Plot("Mixed Pepper").days(1, step=0.1).moisture()[0], 0.7)


def test_soil_weather_and_thirst_change_how_fast_it_dries():
    def lost(kind="Mixed Pepper", **settings):
        return 0.9 - Plot(kind, **settings).days(1, step=0.1).moisture()[0]
    close(lost(soil="sandy"), 0.30)
    close(lost(soil="clay"), 0.12)
    close(lost(weather="hot"), 0.32)
    close(lost("Lettuce_little_gem"), 0.26)
    close(lost("Marigold"), 0.14)
    close(lost("Lettuce_little_gem", soil="sandy", weather="hot"), 0.2 * 1.3 * 1.5 * 1.6)


def test_rain_waters_everything():
    p = Plot("Mixed Pepper", "Basil", weather="rainy", moisture=0.1).days(1, step=0.1)
    close(p.moisture()[0], 0.1 + 0.5 - 0.2 * 0.4)
    assert min(p.moisture()) > DRY_BELOW
    assert max(Plot("Basil", weather="rainy", moisture=0.95).days(2, step=0.1).moisture()) <= 1.0


def test_soil_is_never_wetter_or_drier_than_possible():
    assert Plot("Basil", moisture=0.1).days(3, step=0.1).moisture() == [0.0]


def test_dry_means_what_the_brain_calls_dry():
    """The panel's "needs water" has to match what the robot will decide."""
    from growmate_demo.robot import reading_for
    for m in [i / 1000 for i in range(0, 1001)]:
        assert (reading_for(m) >= 400) == (m <= DRY_BELOW), m


def test_plants_grow_to_full_size_and_stop():
    for kind, days in GROW_DAYS.items():
        p = Plot(kind, moisture=1.0, day_s=60)
        for _ in range(math.ceil(days) + 1):
            for i in p.robot.moisture:
                p.robot.moisture[i] = 1.0
            p.days(1, step=0.1)
            p.s.weeds.clear()
        assert p.growth() == [1.0], (kind, p.growth())


def test_a_sown_seed_comes_up_within_a_day_if_its_soil_is_damp():
    for grow, days in (("quick", 0.25), ("normal", 0.5), ("slow", 1)):
        plot = Plot("Basil", grow=grow)
        plot.g.plants[1].growth = -0.1
        assert -0.1 < plot.days(0.9 * days).g.plants[1].growth < 0, grow
        assert plot.days(0.2 * days).g.plants[1].growth >= 0, grow
    dry = Plot("Basil", moisture=0.1)
    dry.g.plants[1].growth = -0.1
    assert dry.days(1).g.plants[1].growth == -0.1


def test_growing_speed():
    for grow, share in (("quick", 2 / 9), ("normal", 1 / 9), ("slow", 0.5 / 9)):
        close(Plot("Mixed Pepper", grow=grow).days(1, step=0.1).growth()[0], share)


def test_dry_plants_wait_and_recover():
    p = Plot("Basil", moisture=0.2).days(1, step=0.1)
    assert p.growth() == [0.0]
    index = next(iter(p.g.plants))
    assert droop(0.9) == 0 and droop(DRY_BELOW) == 0 and 0 < droop(0.2) < 1 and droop(0.0) == 1
    p.robot.moisture[index] = 0.9
    p.days(1, step=0.1)
    close(p.growth()[0], 1 / GROW_DAYS["Basil"])                # as if it had never been dry


def test_weeds_slow_only_their_neighbours():
    p = Plot("Mixed Pepper", "Mixed Pepper", "Mixed Pepper")
    first = p.g.plants[1]
    p.s.weeds[1] = (first.x + 249, first.y)
    p.days(1, step=0.1)
    near, *others = p.growth()
    close(near, 0.5 / 9)
    # The second stands 151 mm from the weed, the third 551 mm.
    close(others[0], 0.5 / 9)
    close(others[1], 1 / 9)


def test_weeds_come_up_clear_of_the_plants():
    p = Plot(name="maynooth", weather="mild", day_s=60)
    for day in range(40):
        p.s.skip_to_morning()
        if day == 0:
            assert p.s.day == 2 and len(p.s.weeds) >= 1         # the first comes on day 2
    assert len(p.s.weeds) == rules.MOST_WEEDS
    reach = p.g.workspace()
    for x, y in p.s.weeds.values():
        assert 200 <= x <= reach["x_max"] - 100 and 50 <= y <= reach["y_max"] - 50
        assert min(math.hypot(q.x - x, q.y - y) for q in p.g.plants.values()) >= 130


def test_a_bigger_bed_gets_more_weeds():
    def weeds(length, width, days=12):
        p = Plot(length=length, width=width)
        for _ in range(days):
            p.s.skip_to_morning()
        return len(p.s.weeds)
    assert weeds(6, 3) > weeds(3, 1.5) >= 1


def test_changing_weather_is_a_mix():
    p = Plot(weather="changing")
    days = [p.s.weather_on(d) for d in range(1, 1001)]
    share = {w: days.count(w) / 1000 for w in ("mild", "hot", "rainy")}
    for w, expected in (("mild", 0.5), ("hot", 0.3), ("rainy", 0.2)):
        close(share[w], expected, by=0.06)
    assert Plot(weather="hot").s.weather_on(5) == "hot"


def snapshot(p: Plot):
    return p.s.day, p.moisture(), p.growth(), p.s.weeds


def test_same_seed_same_weather_and_weeds_whatever_the_frame_rate():
    def run(seed, step):
        return snapshot(Plot("Basil", "Tomato", weather="changing", seed=seed, day_s=60).days(4.5, step))
    assert run(7, 0.01) == run(7, 0.1) == run(7, 0.05)
    seeds = [Plot(weather="changing", seed=s).s for s in range(6)]
    assert len({tuple(s.weather_on(d) for d in range(1, 9)) for s in seeds}) > 1


def test_skipping_equals_waiting():
    waited = Plot("Basil", "Tomato", weather="changing", seed=3).days(3.0005, step=0.1)
    skipped = Plot("Basil", "Tomato", weather="changing", seed=3)
    for _ in range(3):
        skipped.s.skip_to_morning()
    assert snapshot(waited) == snapshot(skipped)
    assert (skipped.s.day, skipped.s.hour) == (4, 6.0)


def test_it_says_when_a_new_morning_starts():
    p = Plot("Basil", day_s=60)
    mornings = [i for i in range(1, 1501) if p.s.advance(0.1)]
    assert len(mornings) == 2 and abs(mornings[0] - 600) <= 3 and abs(mornings[1] - 1200) <= 3, mornings
    assert 6 <= p.s.hour < 22


if __name__ == "__main__":
    sys.exit(run_tests(globals(), sys.argv[1:]))
