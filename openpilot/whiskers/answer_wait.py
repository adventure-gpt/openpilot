"""How long the power steering heard the real speed before panda's 0, while it is steered by angle. For WhiskersSpasResult, it changes nothing about the
driving (WhiskersPilot).

On the drive of 2027-01-01 (route 4a) the power steering let go of the angle four times by itself. Two guesses: it now and then reads the real 0x366 before
panda's answer has come, or it compares it with the wheels' speed, which is never faked. In all four cases the last answer had waited in panda's queue, 0.9 to
1.2 ms, and that happened to one in seven. So since home29 the answer goes to the front of that queue, and this measures what is left.

panda writes down a message of its own when it hands it to its CAN controller, and the real one only after it has dealt with the answer. So the order in the
log says it: the answer before the real message means that it went out at once, after it that it had to wait. How long is the sum of what was received in
between: a bit takes 2 us. Pauses on the bus aren't in it, so it is the least it can have been.

Not in it either: the answer then waits in the controller for the message that is being sent and for more urgent ones, at least 0.25 ms. Nobody writes
that down. tools/whiskers/answer_waits.py does the same with a recorded drive.
"""
from collections import deque

SPAS11, MDPS11, EMS_366 = 0x390, 0x381, 0x366
RECEIVED, SENT = 0, 128
STEERS, CANCEL = 5, 7
WAITED, LONG = 0.3, 1.0              # ms
LAST, MOST_SPELLS = 5, 40
BIT = 0.002                          # ms


def on_the_bus(size: int) -> float:
  """ms for a message with so many bytes, with the usual number of stuffed bits"""
  return (47 + 8 * size + (34 + 8 * size) // 12) * BIT


class AnswerWait:
  def __init__(self):
    self.spells: list[dict] = []     # one for each time at state 5
    self.spell: dict | None = None
    self.last: deque[float | None] = deque(maxlen=LAST)
    self.stat = -1
    self.early = False               # an answer that was sent before its real message was written down
    self.canceled = False           # by openpilot, since it steers
    self.waits: float | None = None  # ms since the real one, without an answer yet

  def see(self, can, t: float) -> None:
    """can: (address, data, bus) in panda's order, t: s of this drive"""
    for address, dat, src in can:
      if src == RECEIVED:
        if address == EMS_366:
          if self.waits is not None:
            self.answered(None)
          self.waits = None if self.early else 0.0
          if self.early:
            self.answered(0.0)
          self.early = False
        elif self.waits is not None:
          self.waits += on_the_bus(len(dat))
        if address == MDPS11 and len(dat) == 8:
          self.see_state(int.from_bytes(dat[:2], "little") >> 7 & 0xF, t)
      elif src == SENT and address == EMS_366:
        if self.waits is None:
          self.early = True
        else:
          self.answered(self.waits)
          self.waits = None
      elif src == SENT and address == SPAS11 and len(dat):
        self.canceled |= dat[0] & 0xF == CANCEL

  def see_state(self, stat: int, t: float) -> None:
    if stat == STEERS and self.stat != STEERS:
      self.spell = {"t": round(t, 2), "s": 0.0, "answers": 0, "none": 0, "waited": 0, "long": 0, "most": 0.0, "last": []}
      self.last.clear()
      self.canceled = False
      self.spells = [*self.spells, self.spell][-MOST_SPELLS:]
    elif stat != STEERS and self.spell is not None:
      if self.waits is not None:     # the answer to the last one is still on its way: so long at least
        self.last.append(round(self.waits, 2))
      self.spell.update(s=round(t - self.spell["t"], 2), last=list(self.last), to=stat, canceled=self.canceled)
      self.spell = None
    self.stat = stat

  def answered(self, wait: float | None) -> None:
    """ms, or None if the next real one came first"""
    if (s := self.spell) is None:
      return
    wait = None if wait is None else round(wait, 2)
    self.last.append(wait)
    if wait is None:
      s["none"] += 1
      return
    s["answers"] += 1
    s["waited"] += wait > WAITED
    s["long"] += wait > LONG
    s["most"] = max(s["most"], wait)

  def result(self) -> list[dict]:
    """waited: over 0.3 ms, long: over 1 ms, most and last (the last five): ms, null: no answer before the next real one, to: the state it went to,
    canceled: openpilot had asked it to let go. If not, it left by itself"""
    return [dict(s) for s in self.spells]
