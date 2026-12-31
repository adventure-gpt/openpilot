"""How far the big things have come, for the bars on the Sessions page.

By hand is only which pieces a goal is made of. How far each piece is comes from progress.py (git, the 3X and the release's log), so a bar moves by itself
when a version is installed or driven. A piece whose name isn't in improvements.json yet hasn't been begun, and gets going as soon as there is an entry with
that name. An entry that nobody has put anywhere joins the goal of its topic by itself: new work makes a goal bigger, never quietly more finished.
"""

from __future__ import annotations

# how far a piece is, the farthest first
DRIVEN, CAR, OFF, NEXT, TESTING, NONE = "driven", "car", "off", "next", "testing", "none"  # off: it is in the car, but its setting is off
STAGES = (DRIVEN, CAR, OFF, NEXT, TESTING, NONE)
IS = {"car": CAR, "live": CAR, "next": NEXT, "back": NEXT, "testing": TESTING}  # the rest isn't begun
PARTS = {"ordered": TESTING, "arrived": NEXT, "installed": CAR, "done": CAR}  # hardware.json's words. On hold, later or approved: nothing is there yet

GOALS = [
  {"id": "route", "title": "Drives your route by itself", "topic": "route", "pieces": [
    ("Knows where to go, also without a signal", "offline", "places"), ("Tells you the next turn in time", "next-turn", "exit-on-time"),
    ("Slows down for corners", "corner-speed"), ("Turns at corners", "turns"), ("Set speed follows the limit", "auto-speed"),
    ("Your signal at a stop means turn", "signal-stop", "signal-ten"),
    ("Turns when you press the gas", "gas-turn"), ("Finishes a turn that you start", "finish-turn"), ("Gets into the right lane", "route-lanes"),
    ("Changes lanes on your signal alone", "lane-signal"),
    ("Highway ramps", "wide-ramps", "ramp-speed"), ("Slows down for exits by itself", "exit-speed"), ("Merges onto the highway", "highway-merge"),
    ("One switch for all of it", "nav-mode")]},
  {"id": "smooth", "title": "Drives like a limo", "topic": "cars", "pieces": [
    ("A soft end to every stop", "limo-stop"), ("No creeping at the end", "creeping"), ("Rolls on with slow traffic", "rolling-traffic"),
    ("Comfortable distance", "closer-behind"), ("Quicker starts", "quicker-starts"), ("Calm behind a steady car", "steady-lead"),
    ("Soft for a slower car far ahead", "far-slower-car"), ("Soft when a car cuts in", "cut-in"), ("Bends at a good speed", "bends", "bend-feel"),
    ("No braking for curves that aren't there", "highway-curves", "ramp-beside", "turn-over")]},
  {"id": "signs", "title": "Stop signs and red lights", "topic": "stops", "pieces": [
    ("Signs that are on the map", "known-sign"), ("Signs the map doesn't know", "rolled-sign"), ("Its own camera sees signs and lights", "sign-camera"),
    ("Stops at the line", "stop-place"), ("Ignores signs that aren't yours", "wrong-signs", "ramp-signs"), ("Ignores signs behind you", "tunnel-signs"),
    ("The gas waves it through", "gas-waves"),
    ("Stops where you always stop", "learned-stops"), ("Traffic lights at night", "night-lights"), ("The camera also with a destination", "signs-on-route")]},
  {"id": "steering", "title": "Steering, up to lock to lock", "topic": "turns", "pieces": [
    ("More power at low speed", "power"), ("Quicker steering", "quicker-steering"), ("Keeps steering after you brake", "steer-after-brake"),
    ("Keeps right without lines", "keep-right"), ("Test of the full strength, standing still", "lot-test"),
    ("Full strength for tight turns", "full-steering")]},
  {"id": "radar", "title": "Radar and emergency braking", "topic": "", "pieces": [
    ("Uses the Sonata's radar", "radar"), ("Standing cars on a fast road", "standing-fast"), ("A car ahead that brakes hard", "hard-braking"),
    ("A car behind the one that leaves", "cut-out"), ("Merging cars, sooner", "merging-car"), ("Ignores the next lane", "other-lane"),
    ("Room where your lane ends", "lane-ends"), ("The box at the radar", "part:radar"), ("Factory emergency braking stays on", "aeb")]},
  {"id": "hardware", "title": "Cameras and computer in the car", "topic": "", "done": "done", "pieces": [
    ("One plan for all of it", "part:plan"), ("Computer under the seat", "part:compute"), ("1 TB disk", "part:storage"),
    ("Side and rear cameras", "part:cameras"), ("Driving with those cameras", "camera-driving")]},
  {"id": "cloud", "title": "WhiskersCloud and your drives", "topic": "cloud", "done": "live", "pieces": [
    ("All of your drives, kept", "archive"), ("Makes room by itself", "archive-room"), ("Links to a drive", "share-links"), ("Video editor", "editor"),
    ("Shows where it was driving", "engaged-band"), ("Its own look and icon", "cloud-look"), ("The 3X's settings on your phone", "phone-settings")]},
]  # fmt: skip
# entries that are finished or belong to none of the goals. What isn't here and in no goal is new
APART = set("""second-sign needless-stop modes camera-pauses route-lag split-road keep-up long-drive behind-cars route-model take-control you-steer
  cyclists nudges training cameras compute gps-lost continue-trip route-kept captive-wifi your-settings address mapbox map-holes limit-sign one-press cancel
  quiet-directions start-screen road-memory gps-file no-late-signal route-model-time agents-page improvements-page""".split())


def stage(names: tuple[str, ...], status: dict[str, str], driven: set[str], parts: dict[str, str], off: set[str]) -> str:
  """Of the part that is the least far."""

  def one(name: str) -> str:
    if name.startswith("part:"):
      return PARTS.get(parts.get(name[5:], ""), NONE)
    got = IS.get(status.get(name, ""), NONE)
    if got != CAR:
      return got
    if name in off:
      return OFF
    # only the version for the test has it, which is no version for driving
    return DRIVEN if name in driven else NEXT if name == "lot-test" else CAR

  return max(map(one, names), key=STAGES.index)


def look(items: list[dict], status: dict[str, str], driven: set[str], parts: dict[str, str], off: set[str]) -> list[dict]:
  placed = {name for g in GOALS for _, *names in g["pieces"] for name in names} | APART
  out = []
  for g in GOALS:
    new = [(i["title"], i["id"]) for i in items if i["id"] not in placed and g["topic"] and i.get("topic") == g["topic"]]
    pieces = [{"text": text, "stage": stage(tuple(names), status, driven, parts, off), "items": [n for n in names if n in status],
               "waits": any(parts.get(n.removeprefix("part:")) == "hold" for n in names if n.startswith("part:"))}
              for text, *names in [*g["pieces"], *new]]  # fmt: skip
    pieces.sort(key=lambda p: STAGES.index(p["stage"]))
    out.append({"id": g["id"], "title": g["title"], "done": g.get("done", "in your car"), "pieces": pieces,
                "counts": {s: sum(p["stage"] == s for p in pieces) for s in STAGES}})  # fmt: skip
  return out
