"""Whether the power steering is about to read the real speed, and not panda's 0 (WhiskersPilot). For spas_steering.py.

The engine computer sends the real speed (0x366) every 10 ms, and panda's 0 follows each one 0.3 ms later or more. The power steering seems to look only once
in 10 ms, by a clock of its own. If it looks right after the real one, it sees the real speed and lets go of the angle within a second. The two clocks drift,
so that lasts for up to 90 s, a third of the time in all.

When it looks nobody can see, but its own message 0x251 goes out by the same clock. How many ms after the real 0x366 that is can be found from the order of
the messages: what lies in between took at least its own length, and what lies between it and the next 0x366 as well. Over 2 s that leaves about half a ms.
The result is pulled toward the middle of the 10 ms, by up to 1 ms with a bus as busy as this one. So the limits below are for what this file says.

Asked on 00000042 to 00000051, all with panda's answers, as this file would have said it at the first 0 (whiskers-lab/spas37/clk.py):

  0x251 after the real 0x366    began    let go by itself, without a fault
  3.7 to 5.6 ms (bad)           22       18, all within a second
  any other                     32       5: after 0.1, 1.1, 5, 24 and 39 s

The rule was found on the other drives. 00000051 came later, and all 13 times of letting go there were at 4.2 to 5.3 ms, 12 of them as measured here.

Since 00000054 from 3.5 ms on: that drive waited until the clock said 3.6, asked twice, and got a no both times. With it, all starts on the road near that limit
(whiskers-lab/clock35/starts.py, 73 in all):

  3.6 to 3.65 ms                4        none held, all within 0.1 s
  3.4 to 3.55                   5        all began: three went on for 4.9 to 10 s, one for 8 s, one until the driver took the wheel

So three that went well, at 3.5 to 3.55, would wait now. The upper limit stays: 5.65 to 5.75 began 3 times of 4.
"""
from collections import deque

import numpy as np

EMS_366, MDPS12 = 0x366, 0x251
CYCLE, STEP = 10.0, 0.1              # ms
BINS = round(CYCLE / STEP)
WINDOW = 200                         # of its messages, 2 s
ENOUGH = 100
BAD = (3.5, 5.6)                     # ms. spas_steering.py's TRIAL_CLOCK has to lie outside of it
SURE, SHARP = 0.9, 2.5               # of them have to agree, on no more than so many ms
EVERY = 20                           # messages, 0.2 s


def on_the_bus(size: int) -> float:
  """ms for a message with so many bytes, with the usual number of stuffed bits"""
  return (47 + 8 * size + (34 + 8 * size) // 12) * 0.002


class SpeedClock:
  def __init__(self):
    self.phase: float | None = None  # ms, None if it isn't known
    self.since_real: float | None = None  # ms of messages since the last real 0x366
    self.own: list[float] = []       # the same, at each 0x251 since then
    self.seen: deque[tuple[int, int]] = deque()
    self.votes = np.zeros(BINS + 1, np.int32)
    self.count = 0

  @property
  def bad(self) -> bool:
    return self.phase is not None and BAD[0] <= self.phase <= BAD[1]

  def see(self, can) -> None:
    """can: (address, data, bus) in panda's order"""
    for address, dat, src in can:
      if src != 0:
        continue
      if address == EMS_366:
        for at in self.own if self.since_real is not None else ():
          self.vote(at, CYCLE - (self.since_real - at))
        self.since_real, self.own = 0.0, []
      elif self.since_real is not None:
        self.since_real += on_the_bus(len(dat))
        if address == MDPS12:
          self.own.append(self.since_real)
        if self.since_real > CYCLE:  # a real one is missing
          self.since_real, self.own = None, []

  def vote(self, earliest: float, latest: float) -> None:
    low, high = max(0, int(earliest / STEP)), min(BINS, int(latest / STEP) + 1)
    if low >= high:
      return
    self.votes[low:high] += 1
    self.seen.append((low, high))
    if len(self.seen) > WINDOW:
      low, high = self.seen.popleft()
      self.votes[low:high] -= 1
    self.count += 1
    if self.count % EVERY == 0 and len(self.seen) >= ENOUGH:
      most = int(self.votes.max())
      best = np.flatnonzero(self.votes >= most - 1)
      sharp = most >= SURE * len(self.seen) and (best[-1] - best[0]) * STEP <= SHARP
      self.phase = float(best.mean()) * STEP if sharp else None
