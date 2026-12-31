"""Keep Steering After Braking (WhiskersPilot). The driver's brake ends the speed control and pauses the steering, which comes back when the brake is let go.
Set or Resume brings the speed control back.

NOT IN THE CAR since 2026-12-31: no setting turns it on anymore, only the simulator does. On a drive with it the engine went to full throttle against the
driver's brake: the car controller read the option before card had set it, so the car's brake controller was told that the cruise control goes on. And the
operator doesn't want it: the brake has to switch everything off. A saved WhiskersSteerWhileBraking means nothing.

card decides once per drive and puts it into CarParams' safety parameter. panda, card, selfdrived, controlsd and the car controller all read it from there.
panda enforces it: after a brake press it lets steering through only while the brake is up, and no gas or braking until Set or Resume.

What ends the steering as well: Cancel, the cruise control's main button, hard braking, panda refusing it, and the driver turning the wheel through a corner.
That last one because people brake and then simply drive on by hand: on drives 20 and 21 for up to two minutes, through corners and into the driveway.
And the lever out of Drive while the car stands, without an alarm: from D to P it passes R for 0.2 s, and that called for taking control, in red and loud.
"""
from __future__ import annotations

import os

from opendbc.car.hyundai.values import allow_steer_after_braking, steers_after_braking
from opendbc.car.structs import car
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog

ButtonType = car.CarState.ButtonEvent.Type
GearShifter = car.CarState.GearShifter
SPEED_BUTTONS = (ButtonType.accelCruise, ButtonType.decelCruise)
SIMULATED = "WHISKERS_SIM_STEER_AFTER_BRAKING"  # sim_drive.py's scenes with it

HARD_BRAKING = -4.0   # m/s^2: something is wrong, and the wheel is the driver's until they engage again
BY_HAND = 45.0        # degrees of the wheel, with the driver's hand on it
BY_HAND_SECONDS = 0.5
REFUSED = 50          # messages in a second. Steering goes out 100 times a second, and a few are refused at every press of the brake


def allow(CP) -> bool:
  """For card. Never in a car, see above."""
  allowed = os.getenv(SIMULATED) == "1" and allow_steer_after_braking(CP)
  if allowed:
    cloudlog.event("steering stays on after braking")
  return allowed


class BrakePause:
  """Whether the brake has ended the speed control: from the press until Set or Resume, by panda's rule. selfdrived and card each keep one, from the same
  carState. As without the option, Set at a stop with the foot still on the brake counts, and the speed control starts when the brake is let go."""

  def __init__(self, CP):
    self.option = steers_after_braking(CP)
    self.paused = False
    self.resumed_by = None  # the button that has just brought the speed control back
    self._braked = False
    self._pressed = None    # Set or Resume, pressed while standing on the brake

  def update(self, CS, engaged: bool) -> bool:
    """engaged: WhiskersPilot is on."""
    fresh = CS.brakePressed and not self._braked
    self._braked, self.resumed_by = CS.brakePressed, None
    if not self.option or not engaged:
      self.paused, self._pressed = False, None
    elif fresh or (CS.brakePressed and not CS.standstill):
      self.paused, self._pressed = True, None
    elif self.paused:
      self._pressed = next((b.type.raw for b in CS.buttonEvents if b.type in SPEED_BUTTONS and not b.pressed), self._pressed)
      if self._pressed is not None and not CS.brakePressed:
        self.paused, self.resumed_by, self._pressed = False, self._pressed, None
    return self.paused


class TakenOver:
  """Whether the driver has taken over for good while only the steering is on"""

  def __init__(self):
    self._by_hand = 0.0  # s

  def update(self, CS, paused: bool) -> bool:
    turning = paused and CS.steeringPressed and abs(CS.steeringAngleDeg) > BY_HAND
    self._by_hand = self._by_hand + DT_CTRL if turning else 0.0
    return paused and (self._by_hand >= BY_HAND_SECONDS or (CS.brakePressed and CS.aEgo < HARD_BRAKING) or
                       any(b.type == ButtonType.mainCruise and b.pressed for b in CS.buttonEvents))


def put_out_of_drive(CS, paused: bool) -> bool:
  """The driver has stopped, with only the steering on, and moves the lever: they are done. Rolling is another matter, and keeps its warnings."""
  return paused and CS.standstill and CS.gearShifter in (GearShifter.park, GearShifter.neutral, GearShifter.reverse)


class SteeringRefused:
  """Whether panda has stopped letting the steering through while only that is on. panda's controlsAllowed can't tell: it is about the speed control, too."""

  def __init__(self):
    self._frames, self._before = 0, None

  def update(self, watching: bool, blocked: int) -> bool:
    if not watching or self._before is None:
      self._frames, self._before = 0, blocked if watching else None
      return False
    if blocked - self._before > REFUSED:
      return True
    self._frames += 1
    if self._frames * DT_CTRL >= 1.0:
      self._frames, self._before = 0, blocked
    return False
