"""Which question comes next in "Test Angle Steering Above 25 mph" (WhiskersSpasSpeedOne, off by default), and what the answer is (WhiskersPilot).
For spas_steering.py, which does the trials. They are always on straight road.

The power steering ends steering by angle with a fault 5.01 s after the first false 0 km/h, at more than 25.5 mph on the dash. Two things might keep that away:
1 km/h instead of 0, and hearing the real speed now and then. Each fault costs a warning light, so both are tried at once first:

  step   panda's answers                       fault      lets go by itself, twice   12 s, three times
  1      1 km/h, every 9th one left out        no to all  step 2                     step 3
  2      1 km/h, every 19th one left out       no         step 3                     step 3
  3      1 km/h                                no         open                       1 km/h is enough

The first fault ends all of it for good. 9 and 19, not 10 and 20: if the check runs every 20, 50 or 100 ms, every 20th message would always meet it at the
same moment. panda leaves answers out only with a flag (hyundai_real_speed_passes in opendbc's safety/modes/hyundai.h), which it gets when the car starts.
So the next step begins with the next start of the car. After a 0 from openpilot, as for all other angle steering, it never leaves one out.
"""
from opendbc.safety import ALTERNATIVE_EXPERIENCE

EVERY = (9, 19, 0)                   # by step. 0: none is left out
FLAGS = {9: ALTERNATIVE_EXPERIENCE.HYUNDAI_EVERY_9TH_SPEED_REAL, 19: ALTERNATIVE_EXPERIENCE.HYUNDAI_EVERY_19TH_SPEED_REAL, 0: 0}
HELD, LEFT = 3, 2                    # times
KEPT = 12                            # trials, for their lengths
ENDS = ("held", "left", "faults")


class SpeedSteps:
  def __init__(self, on: bool = False, last: dict | None = None):
    """last: result() of the drive before"""
    self.on = on
    before = (last or {}).get("steps") or []
    self.steps: list[dict] = []
    for i, every in enumerate(EVERY):
      step = before[i] if i < len(before) and before[i].get("every") == every else {}
      self.steps.append({"every": every, **{end: int(step.get(end) or 0) for end in ENDS}, "noGaps": bool(step.get("noGaps")),
                         "seconds": list(step.get("seconds") or [])})
    self.begun = self.step           # panda knows this one

  def over(self, step: int) -> bool:
    return self.steps[step - 1]["held"] >= HELD or self.steps[step - 1]["left"] >= LEFT

  @property
  def step(self) -> int:
    """1 to 3"""
    if not self.over(1):
      return 1
    return 2 if self.steps[0]["held"] < HELD and not self.over(2) else 3

  @property
  def answer(self) -> str:
    """Empty while it's open"""
    first, second, third = self.steps
    if first["noGaps"] or second["noGaps"]:
      return "no: 1 km/h doesn't help. panda didn't let the real speed through, so that is open"
    if first["faults"]:
      return "no: 1 km/h doesn't help, nor does the real speed every 9th time or less often"
    if second["faults"]:
      return "no: 1 km/h doesn't help, nor does the real speed every 19th time or less often"
    kept = next((s["every"] for s in (first, second) if s["held"] >= HELD), 0)
    if third["faults"]:
      if kept:
        return f"1 km/h alone doesn't help, the real speed every {kept}th time does"
      return "no: 1 km/h doesn't help. The real speed in between makes it let go"
    if third["held"] >= HELD:
      return "yes: 1 km/h is enough"
    if third["left"] >= LEFT:
      return "open: it lets go by itself with 1 km/h alone, too"
    return ""

  @property
  def runs(self) -> bool:
    return self.on and not self.answer and self.step == self.begun

  @property
  def every(self) -> int:
    """panda leaves out every so many-th answer in this drive's trials, 0: none"""
    return EVERY[self.begun - 1]

  @property
  def alternative_experience(self) -> int:
    """For CarParams, when the car starts"""
    return FLAGS[self.every] if self.runs else 0

  def add(self, end: str, seconds: float, gaps_seen: bool = True) -> None:
    """One of ENDS, how long it was told a false speed, and whether panda left out as many answers as it should"""
    step = self.steps[self.begun - 1]
    step[end] += 1
    step["noGaps"] |= end == "faults" and not gaps_seen
    step["seconds"] = [*step["seconds"], round(seconds, 2)][-KEPT:]

  def result(self) -> dict:
    return {"step": self.step, "every": EVERY[self.step - 1], "answer": self.answer, "steps": [dict(s) for s in self.steps]}
