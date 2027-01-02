"""When the power steering is about to read the true speed, from the order of the messages"""
import random

from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers.speed_clock import BAD, SpeedClock, on_the_bus


def bus(at, seconds, load=0.75, seed=1, drift=0.0):
  """Messages in their order: the real 0x366 every 10 ms, 0x251 at ms after it, and others at random in between. Each waits until the bus is free"""
  rnd, waits = random.Random(seed), []
  for n in range(round(seconds * 100)):
    waits += [(10.0 * n, 0x366, 7), (10.0 * n + (at + drift * n / 100) % 10, 0x251, 8)]
    waits += [(10.0 * n + rnd.uniform(0, 10), 0x500, 8) for _ in range(round(load * 10 / on_the_bus(8)))]
  free, out = 0.0, []
  for t, address, size in sorted(waits):
    free = max(free, t) + on_the_bus(size)
    out.append((free, (address, bytes(size), 0)))
  return out


def heard(at, seconds=5.0, batch=10.0, **more):
  clock, can, end = SpeedClock(), [], batch
  for t, message in bus(at, seconds, **more):
    while t > end:
      clock.see(can)
      can, end = [], end + batch
    can.append(message)
  return clock


class TestSpeedClock(OpenpilotTestCase):
  def test_found(self):
    """As it is on this car's bus: pulled a little toward the middle, as the others in between only say where it can't be"""
    for at in (1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5):
      for seed in range(4):
        clock = heard(at, seed=seed)
        assert clock.phase is not None and abs(clock.phase - at) < 1.1, (at, clock.phase)

  def test_bad(self):
    middle = sum(BAD) / 2
    assert heard(middle).bad and not heard(1.5).bad and not heard(8.0).bad

  def test_the_limits(self):
    """Starts on the road: none at 3.6 to 3.65 ms held, and those at 3.4 and 3.45 did"""
    clock = SpeedClock()
    for bad, phases in ((False, (1.0, 3.4, 3.45, 5.65, 8.0)), (True, (3.5, 3.6, 3.65, 3.7, 5.6))):
      for phase in phases:
        clock.phase = phase
        assert clock.bad == bad, phase

  def test_how_the_messages_come_in_makes_no_difference(self):
    assert len({heard(4.0, batch=b).phase for b in (3.0, 10.0, 31.0)}) == 1

  def test_follows_the_drift(self):
    clock = heard(7.0, seconds=60, drift=-0.07)           # 2.8 then
    assert clock.phase is not None and 2.0 < clock.phase < 3.8

  def test_unknown_is_not_bad(self):
    clock = SpeedClock()
    assert clock.phase is None and not clock.bad
    clock.see([(0x251, bytes(8), 0)] * 50 + [(0x366, bytes(7), 128)] * 50)
    assert clock.phase is None and not clock.votes.any()
    for _ in range(300):                                  # without any real speed after the first one
      clock.see([(0x366, bytes(7), 0)] if _ == 0 else [(0x251, bytes(8), 0), (0x500, bytes(8), 0)])
    assert clock.phase is None

  def test_an_idle_bus_says_nothing(self):
    assert heard(4.7, load=0.0).phase is None

  def test_nothing_piles_up(self):
    clock = heard(4.0, seconds=30)
    assert len(clock.seen) <= 200 and len(clock.own) < 5 and clock.votes.max() <= 200 and clock.votes.min() >= 0
