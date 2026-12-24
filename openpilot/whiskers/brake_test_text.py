"""What the screen and Settings say about the one-stop brake test (WhiskersPilot). The steps themselves are in brake_test.py.

Lines are short: beside the map the camera view is narrow, and a long line is drawn smaller.
"""
import math

from openpilot.system.ui.lib.multilang import tr_noop

START_MPH, TEST_MPH = (20, 30), 25
AGAIN = "Press Set again on an empty road"

# braked, m/s^2: from YES the car brakes clearly harder than the usual 3.5 and the 4 no public log goes beyond. Below JUDGE something
# else was going on, such as a wet road or a hill.
YES, JUDGE = 4.5, 3.0

UNAVAILABLE = {
  "strongBrakingOff": "Turn on Stronger Braking, restart car",
  "noSpeedControl": "WhiskersPilot can't brake this car",
}
# Set was pressed and it didn't start, or it stopped by itself before braking
NOT_NOW = {
  "tooSlow": ("Too Slow for Brake Test", "Press Set at {start}"),
  "tooFast": ("Too Fast for Brake Test", "Press Set at {start}"),
  "notEngaged": ("Brake Test Not Started", "Press Set again, then release the gas"),
  "gas": ("Brake Test: Release the Gas", "It starts once the gas is released"),
  "carAhead": ("Brake Test: Car Ahead", AGAIN),
  "curve": ("Brake Test: Road Not Straight", AGAIN),
  "signal": ("Brake Test: Turn Signal On", AGAIN),
  "speedNotReached": ("Brake Test: Speed Not Steady", AGAIN),
  "handingBack": ("Brake Test Stopped", AGAIN),
  "wouldSlow": ("Brake Test: Not Clear Ahead", AGAIN),
}
ENDED = {
  "gas": "Gas pressed",
  "brake": "Brake pressed",
  "cancel": "Cancel pressed",
  "button": "Button pressed",
  "steering": "You steered",
  "disengaged": "Disengaged",
  "notStopped": "The car didn't stop",
  "fault": "Car fault",
}

# what the number means: (second line on the screen, the sentence in Settings)
VERDICTS = {
  "yes": (tr_noop("Beats 4: keep Stronger Braking on"),
          tr_noop("Your car brakes harder than 4 m/s². Keep Stronger Emergency Braking on.")),
  "no": (tr_noop("Not over 4: Stronger Braking adds little"),
         tr_noop("Your car did not clearly brake harder than 4 m/s². Stronger Emergency Braking adds little, and does no harm.")),
  "weak": (tr_noop("Too weak to judge: test again"),
           tr_noop("It braked too little to judge. Test again on a flat, dry road.")),
  "unfinished": (tr_noop("Ended early: no answer"),
                 tr_noop("It ended before the car stood, so this is no answer. Test again.")),
  "fault": (tr_noop("Car fault: turn Stronger Braking off"),
            tr_noop("Your car reported a cruise fault. Turn Stronger Emergency Braking off.")),
}


def verdict(braked: float, stopped: bool, fault: bool) -> str:
  """Which of VERDICTS a test came to"""
  if fault:
    return "fault"
  if braked >= YES:
    return "yes"
  if not stopped:
    return "unfinished"
  return "no" if braked >= JUDGE else "weak"


def speed(mph: float, metric: bool) -> str:
  return f"{round(mph * 1.609 / 5) * 5} km/h" if metric else f"{mph} mph"


def brake_test_text(state, metric: bool) -> tuple[str, str, bool, bool]:
  """(title, second line, whether it is about to brake or braking, whether to chime)"""
  step, reason = str(state.step), str(state.reason)
  start = f"{speed(START_MPH[0], metric).split()[0]} to {speed(START_MPH[1], metric)}"
  if step == "unavailable":
    return "Brake Test Can't Run", UNAVAILABLE.get(reason, ""), False, False
  if step == "ready":
    if reason in NOT_NOW:
      title, text = NOT_NOW[reason]
      return title, text.format(start=start), False, False
    return "Brake Test Ready", f"Empty road? Press Set at {start}", False, False
  if step == "speedUp":
    return f"Brake Test: Going to {speed(TEST_MPH, metric)}", "Gas, brake or any button ends it", False, False
  if step == "hold":
    return f"Brake Test: Hard Stop in {max(math.ceil(state.countdown), 1)}", "Check behind you. Brake ends it", True, True
  if step == "brake":
    return "Brake Test: Braking Hard", "Gas, brake or any button ends it", True, False
  if step in ("done", "finished"):
    line = VERDICTS[verdict(state.braked, True, False)][0]
    title = f"Done: {state.braked:.1f} m/s². Press Gas" if step == "done" else f"Brake Test Done: {state.braked:.1f} m/s²"
    return title, line, False, False
  if reason == "fault":
    return "Brake Test Ended", VERDICTS["fault"][0], True, True
  why = ENDED.get(reason, "Stopped")
  return "Brake Test Ended", f"{why}. Braked at {state.braked:.1f} m/s²" if state.braked > 0 else f"{why}. Normal driving", False, False
