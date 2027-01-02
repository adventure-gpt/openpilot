"""Every optional feature of this fork that is a plain setting, in one list (WhiskersPilot).

Settings draws its switches from here (ui/whiskers/feature_items.py), researchd writes them into every drive's record, and tests/test_features.py
checks that each one is in params_keys.h with the same default, has its place in Settings, and is described in docs/whiskerspilot/FEATURES.md.
Settings with more than a switch to them (the driving model, driver monitoring, lane changes, comma) are in ui/whiskers/settings.py and research.py.

Defaults: on for what only tells or shows something, or only makes driving gentler. Off for what steers, brakes or listens in a new way, as long as
nobody has tried it in the car, and for what contacts a new service. Since 2026-12-30 every drive of the operator's is a test drive: what passed
its tests is on for him from the start, also after a reset, and still says that nobody has tried it. Off stays what raises a limit of the panda, contacts a
new service or records sound, what he turned off, and what the tests don't bear out yet.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
  from openpilot.common.params import Params

Value = bool | int | str


def tr_noop(text: str) -> str:
  """Marks a text for translation, as the one in multilang.py does. No import from there: tools/whiskers/feature_table.py runs anywhere."""
  return text


class Place(StrEnum):
  """The tab in Settings, Whiskers."""
  DRIVING = "driving"
  ALERTS = "alerts"
  SCREEN = "screen"
  NAVIGATION = "navigation"
  DRIVES = "drives"
  SETUP = "setup"


@dataclass(frozen=True)
class Feature:
  param: str
  place: Place
  title: str
  description: str
  default: Value = False
  choices: tuple[tuple[Value, str], ...] = ()  # more than on and off: each value and its button
  parked: bool = False      # can only be changed while the car is off
  next_drive: bool = False  # read once, when the drive starts
  untried: bool = True      # nobody has used it in the car yet, and Settings says so. After the first drive with it, set this to False
  waits_for: str = ""       # not usable yet, and why. The switch is there but can't be turned on


FEATURES: tuple[Feature, ...] = (
  # *** Driving ***
  Feature("WhiskersFullStop", Place.DRIVING, tr_noop("Complete Stop, Then Wait for You"), tr_noop(
    "When WhiskersPilot plans to stop and no car ahead is the reason, it stops completely and stays until you press the gas, also when a light turns " +
    "green. Behind other cars it goes on by itself. Also slows down for stop signs that the map on this device knows and the camera may miss; the gas " +
    "pedal waves one through. It can still miss a sign or a light: be ready to brake."), default=True, next_drive=True, untried=False),
  Feature("WhiskersStopAtLine", Place.DRIVING, tr_noop("Stop Closer to the Line"), tr_noop(
    "Stops up to 6 feet farther ahead at a stop sign when the camera shows that there is room: up to 3 feet to a painted stop line that it " +
    "sees, or up to 6 feet where it sees the sign, the road and no line. At a red light it moves up by as much as 8 feet, but only to a painted line " +
    "that it surely sees. " +
    "Otherwise it stops where the driving model wants to. Needs Look for Signs and Lights."),
    default=True, next_drive=True),
  Feature("WhiskersEarlyBraking", Place.DRIVING, tr_noop("Brake Earlier and Evenly"), tr_noop(
    "Starts to slow down as soon as the driving model plans to, at an even pace, instead of late and hard."), default=True, next_drive=True, untried=False),
  Feature("WhiskersCurveSpeed", Place.DRIVING, tr_noop("Slow Down for Curves"), tr_noop(
    "Slows down gently before curves that the camera sees, with or without a route. The map on this device helps to tell how sharp they are, and never " +
    "brakes for a curve alone."), default=True, next_drive=True, untried=False),
  Feature("WhiskersLeadRoom", Place.DRIVING, tr_noop("More Room Behind Cars"), tr_noop(
    "Keeps about a third of a second more to the car ahead in every personality, and starts to slow down earlier for a slower or stopped one."),
    default=True, next_drive=True, untried=False),
  Feature("WhiskersKeepSpeed", Place.DRIVING, tr_noop("Keep Up Speed"), tr_noop(
    "On clear road, speeds up gently toward your set speed when the driving model is content with less. Not when there is a car, stop, light, curve or " +
    "turn ahead that it would have to slow down for again. Also brakes no harder than it takes for a slower car while it is still far ahead. " +
    "Needs the map details of the area on this device. The model may be slow for a reason that this doesn't know: watch the road."),
    default=True, next_drive=True, untried=False),
  Feature("WhiskersLimitPress", Place.DRIVING, tr_noop("New Speed Limit with One Press"), tr_noop(
    "When the speed limit on the map changes, a plate under the limit sign says which button to press for 20 seconds, such as RES + for 35. Press that " +
    "button once and briefly, and the set speed jumps straight to the number. Don't want it? Do nothing, it goes away. A long press still changes the " +
    "set speed by 5. The map can be wrong: look at the number first."),
    default=1, choices=((0, tr_noop("Off")), (1, tr_noop("The limit")), (2, tr_noop("5 over"))), next_drive=True),
  Feature("WhiskersAutoSetSpeed", Place.DRIVING, tr_noop("Set Speed Follows the Limit"), tr_noop(
    "When the speed limit on the map changes, the set speed becomes the new limit plus the number below. What you choose with + or -, or with Set above " +
    "the limit or well below it, stays until the next change. While it is well below the limit, a higher one is only offered. On a ramp onto a highway " +
    "it goes up after the last tight curve. A much lower limit, or a highway's while you are much slower, is only offered at first, unless you follow a " +
    "route. The map can be wrong, and it can miss work zones: watch the signs. Needs WhiskersPilot's gas and brake and the map on this device."),
    default=False, next_drive=True),
  Feature("WhiskersLimitOver", Place.DRIVING, tr_noop("Over or Under the Limit"), tr_noop(
    "For Set Speed Follows the Limit: how much is added to the limit, in mph, or km/h with metric units. 0 is the limit itself."),
    default=5, choices=((-5, "-5"), (0, "0"), (3, "+3"), (5, "+5"), (7, "+7"), (10, "+10"), (15, "+15")), next_drive=True),
  Feature("WhiskersDashSpeed", Place.DRIVING, tr_noop("Set Speed as on the Dash"), tr_noop(
    "The car's speedometer shows a little more than the car drives, about 1 to 2 mph at 70. With this the car settles where the dash shows your set " +
    "speed. Without it the dash shows more than you have set. Needs WhiskersPilot's gas and brake."), default=True, next_drive=True),
  Feature("WhiskersSteadyFollow", Place.DRIVING, tr_noop("Steadier Behind Cars"), tr_noop(
    "On the highway the car speeds up toward the average speed of the car ahead, instead of following every little change with the gas and then the " +
    "brake. It only ever gives less gas, and never brakes less. It lets go when that car really drives off, and when you signal."),
    default=True, next_drive=True),
  Feature("WhiskersHillSpeed", Place.DRIVING, tr_noop("Steady Speed on Hills"), tr_noop(
    "Gives gas as soon as a rise begins, and takes it back as it ends. The car does that by itself, but about a second late, and loses or gains a few " +
    "mph on hilly roads. It never makes firm braking weaker. Needs WhiskersPilot's gas and brake."), default=True, next_drive=True),
  Feature("WhiskersCalmModel", Place.DRIVING, tr_noop("Fewer False Slowdowns"), tr_noop(
    "When the driving model brakes lightly for something far ahead, and neither the map nor the camera's search for cars knows a reason, the car only " +
    "lifts off until the model has meant it for two seconds. Firmer braking, and braking for anything near, is never held back. Needs the map on " +
    "this device."), default=True, next_drive=True, untried=False),
  Feature("WhiskersCoastDown", Place.DRIVING, tr_noop("Ease Down to the Set Speed"), tr_noop(
    "Coasts down when you lower the set speed or let go of the gas above it, instead of braking for every mph."), default=True, next_drive=True, untried=False),
  Feature("WhiskersTurnSpeed", Place.DRIVING, tr_noop("Slow Down for Your Turns"), tr_noop(
    "Slows down to about 10 mph for a turn on your route once you signal that way, or once the driving model plans to turn, and only a little without that. " +
    "The car may then turn by itself: it doesn't wait for oncoming cars, and it may cut the corner, so be ready to brake and steer. Says so when it isn't " +
    "going to turn."), default=True, next_drive=True, untried=False),
  Feature("WhiskersSignalTurn", Place.DRIVING, tr_noop("Slow Down for a Turn You Signal"), tr_noop(
    "Without a route: slows down to about 12 mph for the next street on the side of your turn signal, or for a driveway if there is no street, and " +
    "for the curves of a highway exit when you signal for it. It goes by the map on this device and can pick the wrong one. " +
    "You steer, brake for other cars, and press the gas if it slows down too much or too early."),
    default=True, next_drive=True),
  Feature("WhiskersTryTurns", Place.DRIVING, tr_noop("Try Tight Turns"), tr_noop(
    "Turns at corners on your route when you signal that way, as far as the steering can. It always waits for your gas: hold it for about two seconds once " +
    "the way is clear, and it tries the turn. A tap only moves the car up, and the brake calls the turn off. It can't see oncoming cars, bicycles or " +
    "people for you: look first, and be ready to brake and steer. Your signal doesn't pause the steering there. " +
    "Needs a destination, the map on this device and the driving model for routes."), next_drive=True),
  Feature("WhiskersBendSpeed", Place.DRIVING, tr_noop("Slow Down Before Tight Bends"), tr_noop(
    "Slows down a little before a tight bend that the map and the camera both show, to what the steering can hold. That keeps it from running wide, and from " +
    "braking hard in the bend. It also slows down for some bends that don't need it."), default=True, next_drive=True, untried=False),
  Feature("WhiskersLaneEnds", Place.DRIVING, tr_noop("Make Room Where Your Lane Ends"), tr_noop(
    "Eases off a little when your lane gets narrower and the blind spot sensors see a car beside you, until that car is past. It never brakes hard and " +
    "doesn't steer for it: change lanes yourself, and brake yourself if it gets tight."), default=True, next_drive=True),
  Feature("WhiskersMergeRoom", Place.DRIVING, tr_noop("Make Room for Cars from a Ramp"), tr_noop(
    "Eases off a little on the highway when the radar sees a slower car come from an on-ramp on the right, so that it fits in ahead of you. It never brakes " +
    "hard and only sees cars ahead of your bumper: brake yourself if it gets tight."), default=True, next_drive=True),
  Feature("WhiskersMapCurves", Place.DRIVING, tr_noop("Slow Down for Curves on the Map"), tr_noop(
    "Starts to slow down for ramps, sharp curves and corners on your route before the camera can see them. If the camera then sees a straight road, it " +
    "lets go. It never speeds up."), default=True, next_drive=True, untried=False),
  Feature("WhiskersFactoryCameraLead", Place.DRIVING, tr_noop("Follow Cars with the Car's Own Camera"), tr_noop(
    "Takes the distance and speed of the car ahead from the Sonata's own front camera when WhiskersPilot's camera sees the same car. Meant to notice " +
    "sooner that it brakes. It does nothing if the radar reports objects, which is better."), next_drive=True),
  Feature("WhiskersRadarLead", Place.DRIVING, tr_noop("Follow Cars with the Car's Own Radar"), tr_noop(
    "Takes the distance and speed of the car ahead from the front radar. Only with the extra hardware that keeps the radar and the factory emergency " +
    "braking on, see docs/whiskerspilot/AEB.md. Without it, it does nothing."), default=True, next_drive=True),
  Feature("WhiskersIgnoreRadarPoints", Place.DRIVING, tr_noop("Ignore the Radar's Object Reports"), tr_noop(
    "WhiskersPilot follows and brakes by its camera alone, as if the radar reported nothing. The camera notices hard braking ahead later: keep more " +
    "distance, and brake yourself in fast traffic. The reports are still recorded. It does nothing if the radar doesn't report objects."), next_drive=True),
  Feature("WhiskersCrawlSeen", Place.DRIVING, tr_noop("Below 9 mph, Stop Only for Cars the Camera Saw"), tr_noop(
    "Without it, WhiskersPilot also stops at walking pace for things that only the radar reports, such as signs and parked cars beside the road in a turn. " +
    "The car in front still counts when the camera loses it in the last few feet. It does nothing if the radar doesn't report objects."),
    default=True, next_drive=True),
  Feature("WhiskersSecondWitness", Place.DRIVING, tr_noop("Trust a Car Two Sensors See"), tr_noop(
    "Follows and brakes for a car sooner when the radar or the car's own camera measures it where WhiskersPilot's camera has only a hint of one, and " +
    "notices sooner when somebody cuts in. A sensor alone never brakes. Needs a radar that reports objects, or one of the settings above."),
    default=True, next_drive=True),
  Feature("WhiskersEarlySlowdown", Place.DRIVING, tr_noop("Early Slowdown for Stopped Cars"), tr_noop(
    "Lifts off gently when the radar sees something standing in your lane and the camera is not sure about it yet. The radar alone never brakes. " +
    "Needs a radar that reports objects, or one of the settings above."), default=True, next_drive=True),
  Feature("WhiskersCameraSlowdown", Place.DRIVING, tr_noop("Slow Down for Cars Far Ahead"), tr_noop(
    "Starts to brake lightly when the Sonata's own front camera sees a car far ahead slow down and WhiskersPilot's camera doesn't yet. The gap you keep " +
    "stays as it is. It can also slow down a little for nothing. It does nothing if the radar reports " +
    "objects, or with Follow Cars with the Car's Own Radar."), default=True, next_drive=True),
  Feature("WhiskersSmoothStops", Place.DRIVING, tr_noop("Smoother Stops"), tr_noop(
    "Softer changes in braking and acceleration in stop-and-go traffic. Emergency braking is never softened."), default=True, next_drive=True, untried=False),
  Feature("WhiskersLimoStop", Place.DRIVING, tr_noop("Limo Stop"), tr_noop(
    "Takes away the jolt when the car comes to rest. The car rolls the last few inches on light braking, and only then its brakes clamp to hold it. " +
    "Never close behind a car or in an emergency. Needs Smoother Stops."), default=True, next_drive=True),
  Feature("WhiskersStopNormal", Place.DRIVING, tr_noop("Stopping in Normal Mode"), tr_noop(
    "How the car comes to a stop at signs and behind cars while the driving mode is Normal. Gentle begins earliest, Firm latest. The distance to other " +
    "cars doesn't change. At a red light with nobody ahead it is the same in all three. On snow or ice choose " +
    "Gentle. The car does that by itself only while the wipers run near freezing and for half an hour after, or once it has braked with less than it wanted."),
    default=1, choices=((0, tr_noop("Gentle")), (1, tr_noop("Even")), (2, tr_noop("Firm"))), next_drive=True),
  Feature("WhiskersStopAggressive", Place.DRIVING, tr_noop("Stopping in Aggressive Mode"), tr_noop(
    "The same for the Aggressive driving mode. Only Firm still brakes behind cars as quickly as that mode did before."),
    default=1, choices=((0, tr_noop("Gentle")), (1, tr_noop("Even")), (2, tr_noop("Firm"))), next_drive=True),
  Feature("WhiskersGoNormal", Place.DRIVING, tr_noop("Pulling Off in Normal Mode"), tr_noop(
    "How quickly the car pulls off and speeds up on clear road, and behind a car that drives off, while the driving mode is Normal. " +
    "Calm is as it was before."),
    default=1, choices=((0, tr_noop("Calm")), (1, tr_noop("Brisk")), (2, tr_noop("Strong"))), next_drive=True),
  Feature("WhiskersGoAggressive", Place.DRIVING, tr_noop("Pulling Off in Aggressive Mode"), tr_noop(
    "The same for the Aggressive driving mode."),
    default=2, choices=((0, tr_noop("Calm")), (1, tr_noop("Brisk")), (2, tr_noop("Strong"))), next_drive=True),
  Feature("WhiskersLearnedSteering", Place.DRIVING, tr_noop("Learned Steering"), tr_noop(
    "Adds a small correction from a steering model learned on other Sonatas, mostly felt at low speed. It stays close to the standard " +
    "steering."), default=True, next_drive=True, untried=False),
  Feature("WhiskersLaneGuard", Place.DRIVING, tr_noop("Stay Between the Lines"), tr_noop(
    "Steers a little toward the middle of the lane when the driving model gets close to a line or cuts a curve. It only acts on lines that the camera " +
    "sees clearly, and it is weaker than your hand. In turns at junctions there are no lines to go by: there you still have to watch the corner. " +
    "Around parked cars and cyclists, steer yourself: it holds the car in the lane and doesn't know that they are there."),
    default=True, next_drive=True, untried=False),
  Feature("WhiskersLaneGuardRoom", Place.DRIVING, tr_noop("More Room Around Parked Cars"), tr_noop(
    "On straight roads, Stay Between the Lines lets the car go up to the center line, so it can move over when the driving model goes around something. " +
    "The model often doesn't, and doesn't always see parked cars, cyclists or people: steer around them yourself. " +
    "Needs Stay Between the Lines."), default=True, next_drive=True),
  Feature("WhiskersLearnedCurves", Place.DRIVING, tr_noop("Slow Down for Curves It Knows"), tr_noop(
    "Slows down gently before a curve on a road that this car has driven at least three times, before the camera sees it and without a route. It goes by how " +
    "people took the curve, if they did. Needs Learn the Roads You Drive."), default=True, next_drive=True),
  Feature("WhiskersLearnedStops", Place.DRIVING, tr_noop("Stop Where You Always Stop"), tr_noop(
    "Stops evenly at a line where every drive so far has stopped, five times or three with a stop sign on the map, also if the camera doesn't see why. " +
    "A traffic light that the map doesn't have can become such a place, and then it brakes at green too, unless Look for Signs and Lights is on. " +
    "The gas pedal drives on. Needs Learn the Roads You Drive."), next_drive=True),
  Feature("WhiskersLearnedMargin", Place.DRIVING, tr_noop("More Room Where It Cut a Curve"), tr_noop(
    "Stay Between the Lines keeps a little farther from the inner line in curves where WhiskersPilot came too close to it on earlier drives. Needs Learn " +
    "the Roads You Drive."), default=True, next_drive=True),
  Feature("WhiskersKeepRight", Place.DRIVING, tr_noop("Keep Right Without Lines"), tr_noop(
    "On a two-way road without lane lines, steers a little to the right of the middle, where the driving model alone drives down the middle. It goes by the " +
    "edges of the road that the camera sees and is much weaker than your hand. It gives room when the model steers around something, but it can't see " +
    "parked cars or people itself: watch the right side. Half as strong with a destination set. Steer it to where you want it, and it goes less far."),
    default=True, next_drive=True, untried=False),
  Feature("WhiskersUnansweredStop", Place.DRIVING, tr_noop("Stop if Nobody Answers"), tr_noop(
    "If nobody touches the wheel, a pedal or a button for several seconds while \"Are You There?\" or the steering limit warning asks you to take over, " +
    "WhiskersPilot stays in the lane and brakes gently to a stop. Any touch ends it. It can't switch on the hazard lights. " +
    "Needs WhiskersPilot to control the gas and brakes."), next_drive=True),
  Feature("WhiskersSeenStops", Place.DRIVING, tr_noop("Stop for Signs and Red Lights"), tr_noop(
    "Brakes gently for stop signs on the map and for red lights that the road camera sees, stops completely, and waits until you press the gas. " +
    "With All, also for a sign or light that the map doesn't have. The gas pedal always goes first. It can miss signs and lights and it can " +
    "stop for a wrong one: watch the road behind you, too. Needs WhiskersPilot's gas and brake, and Look for Signs and Lights."),
    default=2, choices=((0, tr_noop("Off")), (1, tr_noop("On Map")), (2, tr_noop("All"))), next_drive=True, untried=False),
  Feature("WhiskersDashDistance", Place.DRIVING, tr_noop("Real Distance on the Dash"), tr_noop(
    "Tells the car's own display the real distance to the car ahead. Other systems of the car read the same messages, so leave it off until the " +
    "emergency braking check is done."), default=True, next_drive=True, parked=True),
  Feature("WhiskersLongFollow", Place.DRIVING, tr_noop("Relaxed Follows Farther"), tr_noop(
    "The Relaxed driving personality keeps 1.75 seconds to the car ahead. Without this it keeps the same 1.45 seconds as Standard."),
    default=True, next_drive=True, untried=False),
  Feature("WhiskersCloseFollow", Place.DRIVING, tr_noop("Closer at Low Speed"), tr_noop(
    "Keeps less distance to a moving car ahead at low speed: about 9 feet less at 10 mph and 14 feet less at 20 mph. From 30 mph on and behind a " +
    "standing car the distance stays as it was, and also while only the camera sees the car. Stops behind a car get firmer, and there is less room if it " +
    "brakes suddenly. Needs Stronger Emergency Braking."),
    default=True, next_drive=True),
  Feature("WhiskersSteerLimitSlowdown", Place.DRIVING, tr_noop("Ease Off When Steering Is at Its Limit"), tr_noop(
    "In a curve where the car's steering motor already gives all it can and that isn't enough, WhiskersPilot slows down a little. It still asks you to " +
    "take over."), default=True, next_drive=True, untried=False),
  Feature("WhiskersSignalPause", Place.DRIVING, tr_noop("Pause Steering on Signal"), tr_noop(
    "Below this speed your own turn signal pauses the steering, for turning at a corner, also at a turn on your route: you steer. Speed control " +
    "stays on. Steering comes back a second after the signal ends. Below this speed a signal does not start a lane change. With 10 mph it starts one " +
    "from 10 mph on, otherwise from 20 mph on."), default=10, next_drive=True,
    choices=((0, tr_noop("Off")), (10, tr_noop("10 mph")), (20, tr_noop("20 mph")), (25, tr_noop("25 mph")), (30, tr_noop("30 mph")))),
  Feature("WhiskersFinishTurn", Place.DRIVING, tr_noop("Finish the Turn You Start"), tr_noop(
    "While your turn signal pauses the steering at a turn on your route: once you have steered about half of the turn and let go of the wheel, " +
    "WhiskersPilot chimes and steers the rest, if the driving model plans it. Not while you brake or stand. Hold the wheel firmly to do it all yourself: it " +
    "can't feel a light hand, and doesn't look for people or oncoming cars. It can end up a few feet beside the way that you would take. Needs " +
    "Pause Steering on Signal, a destination and the driving model for routes."),
    default=True, next_drive=True),
  Feature("WhiskersSignalAtStop", Place.DRIVING, tr_noop("Tell Turns from Lane Changes"), tr_noop(
    "Below 35 mph while you slow down, and close to a stop, your turn signal is taken for a turn: it doesn't start or offer a lane change until " +
    "you switch it off and on again. On one-way roads and highways only close to a stop. Finds more stops with the map on this device."),
    default=True, next_drive=True),
  Feature("WhiskersSetSpeedButtons", Place.DRIVING, tr_noop("Work the Car's Own Cruise Control"), tr_noop(
    "With the car's own cruise control and emergency braking on, WhiskersPilot presses its set-speed buttons to slow down for curves. " +
    "Speed limits are only shown. It does nothing while WhiskersPilot's own gas and brake are on. Do the parked check in the guide first."),
    next_drive=True, parked=True),
  Feature("WhiskersLowSpeedTorque", Place.DRIVING, tr_noop("More Steering Power Below 40 mph"), tr_noop(
    "Lets WhiskersPilot turn the wheel about 6% harder in tight bends and slow turns, less and less up to 40 mph, where it is the usual limit again. The " +
    "panda enforces it, and your hand is still stronger. This is the most that power steering of this kind is known to accept: if the car ever shows a " +
    "steering fault, turn it off. Try it in an empty lot first."), next_drive=True, parked=True),
  Feature("WhiskersLowSpeedTorqueRate", Place.DRIVING, tr_noop("Quicker Steering Below 34 mph"), tr_noop(
    "Lets the steering build up its strength a third faster at low speed: from nothing to all of it in 1.0 instead of 1.3 seconds. It doesn't steer harder, " +
    "and your hand is still stronger. The panda enforces it. If the wheel jerks, or the car ever shows a steering fault, turn it off. Try it in an empty " +
    "lot first."), next_drive=True, parked=True),
  Feature("WhiskersSpasSteering", Place.DRIVING, tr_noop("Steer by Angle at Low Speed"), tr_noop(
    "Up to 25 mph, on straight roads too, WhiskersPilot asks the power steering for an angle, as a parking assistant does, instead of a limited force. " +
    "That way it may turn the wheel much farther. Faster than that the power steering only allows it for 5 seconds, so up to 36 mph it does short, tight " +
    "bends only. " +
    "Your hand on the wheel pauses it, braking ends it. " +
    "Wherever the power steering doesn't take an angle, the usual steering goes on. If the car ever shows a steering fault, turn it off."),
    default=True, next_drive=True, parked=True),
  Feature("WhiskersSpasReturns", Place.DRIVING, tr_noop("Angle Steering Comes Back"), tr_noop(
    "If the power steering lets go of the angle by itself, WhiskersPilot tries again at once, half a second later. If it doesn't hold, the next tries " +
    "come later each time. After a short fault of the power steering it waits for 10 seconds. After a third or a longer fault, or if it never " +
    "holds, it stays off for the rest of the drive. Without this setting it stays off after the second time it lets go. " +
    "The driving screen says when it isn't steering by angle, and why: then steer tight turns yourself. Needs Steer by Angle at Low Speed."),
    default=True, next_drive=True),
  Feature("WhiskersSoftStart", Place.DRIVING, tr_noop("No Swing After Your Turns"), tr_noop(
    "When you have steered a turn yourself and let go of the wheel on straight road, WhiskersPilot brings the car back to its place more gently for about " +
    "3 seconds. Without this setting the wheel could swing far to one side and back. Bends and turns are steered as before."),
    default=True, next_drive=True),
  Feature("WhiskersSpasOnTime", Place.DRIVING, tr_noop("Angle Steering Turns in on Time"), tr_noop(
    "The wheel follows an angle a quarter of a second sooner than the usual steering turns the car. Without this setting, angle steering turns into bends " +
    "and out of them too early, about 7 feet at 19 mph, most noticeably from a right bend to a left one on roads without lane lines. Tight corners and " +
    "anything below 10 mph stay as they were. Needs Steer by Angle at Low Speed."),
    default=True, next_drive=True),
  Feature("WhiskersSpasSpeedOne", Place.DRIVING, tr_noop("Test Angle Steering Above 25 mph"), tr_noop(
    "A test, not a feature. It only runs after you tap \"Speed test today?\" on the driving screen, which is shown while the car stands, and " +
    "the tap counts until the car is switched off. " +
    "Then on straight road at 28 to 34 mph WhiskersPilot steers by angle for 12 seconds, to find out whether the power " +
    "steering allows that for longer than 5 seconds when it is told 1 instead of 0 km/h, and hears the real speed now and then. If it doesn't, " +
    "its warning light can flash once, and the usual steering goes on. Keep your hands on the wheel. It ends for good after one fault, or when " +
    "it has its answer. Needs Steer by Angle at Low Speed."), next_drive=True),
  Feature("WhiskersSpasHoldAtStop", Place.DRIVING, tr_noop("Hold the Wheel at a Stop"), tr_noop(
    "In the last 20 feet before a stop sign or a light, angle steering keeps the wheel where it is, instead of turning it toward where the driving model " +
    "guesses that you will go. It steers as always with your turn signal on, and where your route turns. Needs Steer by Angle at Low Speed."),
    default=True, next_drive=True),
  Feature("WhiskersSpasStraighten", Place.DRIVING, tr_noop("Straighten Wheel After Parking"), tr_noop(
    "Shift to Park and let go of the wheel: after a second and a half it turns to the middle by itself, a little past it and back. Your foot doesn't have to " +
    "be on the brake. It stops at once when you hold the wheel, open a door, press Cancel, shift or turn the car off, and doesn't try again until you park " +
    "the next time. Keep hands and arms out of the wheel. If you turn your wheels to the curb on a hill, hold the wheel or turn this off. " +
    "Needs Steer by Angle at Low Speed."),
    default=True, next_drive=True, parked=True),

  Feature("WhiskersSpasLightTouch", Place.DRIVING, tr_noop("Let Go at a Lighter Touch"), tr_noop(
    "While WhiskersPilot steers by angle, two thirds of the usual push on the wheel is enough to take over. A hand that only rests on the wheel can do it, " +
    "too: then the usual steering goes on, and angle steering comes back when the hand is light again. While the wheel turns fast, as in tight corners, " +
    "it takes the usual push. Needs Steer by Angle at Low Speed."),
    default=True, next_drive=True),
  Feature("WhiskersSpasTorqueBegins", Place.DRIVING, tr_noop("Hold the Turn If Angle Steering Stops"), tr_noop(
    "Only with \"Steer by Angle at Low Speed\". If the power steering lets go of the angle by itself in the middle of a turn, the usual steering takes " +
    "over with most of the force the turn needs, instead of building it up from nothing for almost a second, in which the car would run wide. The panda " +
    "allows that once, and never more than held the wheel a moment before. Still take the wheel when you are told to."),
    default=True, next_drive=True, parked=True),

  # *** Alerts ***
  Feature("WhiskersRunsWide", Place.ALERTS, tr_noop("Take Control Only When Needed"), tr_noop(
    "In a bend that takes all the steering has, \"Take Control\" only comes when the car is about to cross the line on the outside or to leave its path, not " +
    "as soon as it turns a little less than planned. Also warns in slow turns at corners that the steering can't finish."), default=True, next_drive=True),
  Feature("WhiskersTooTight", Place.ALERTS, tr_noop("Turn Too Tight"), tr_noop(
    "Warns with a sound before a turn that is tighter than the car can steer by itself, so that you can steer it yourself. That is so in sharp corners at " +
    "walking or parking speed, and in any turn that needs more than the steering motor gives when the car can't steer it by angle. " +
    "It goes by the driving model's path for the next 4 seconds and by what steers at that moment, and doesn't notice every such turn."), default=True),
  Feature("WhiskersStopAhead", Place.ALERTS, tr_noop("Stop Ahead Warning"), tr_noop(
    "Warns you when the map shows a stop sign ahead and the car isn't slowing down for it, also while you drive by hand. Traffic lights are only shown, " +
    "because the map doesn't know their color. It never brakes. A missing sign on the map means nothing."), default=True),
  Feature("WhiskersGreenLight", Place.ALERTS, tr_noop("Green Light Chime"), tr_noop(
    "A quiet chime when you stand at a light and the sign camera sees it turn green, or the driving model wants to go. Look " +
    "before you drive: it can be wrong."), default=True, untried=False),
  Feature("WhiskersSignCamera", Place.ALERTS, tr_noop("Look for Signs and Lights"), tr_noop(
    "Looks for stop signs and traffic lights in the road camera's picture, four times a second, and joins them with the map. They are shown, and Stop " +
    "Ahead Warning also warns of signs that the map doesn't have and of red lights. It never brakes by itself. It also looks while a route is on. " +
    "It stops when that would hold up the driving model, and says so."), default=True, next_drive=True, untried=False),
  Feature("WhiskersLeadDeparture", Place.ALERTS, tr_noop("Car Ahead Has Left"), tr_noop(
    "A quiet chime when you stand still and the car in front of you has driven off."), default=True),
  Feature("WhiskersRainIce", Place.ALERTS, tr_noop("Rain and Ice"), tr_noop(
    "Reminds you once to leave more room when the wipers have run for a while, and warns once when it is close to freezing outside. It changes nothing " +
    "about the driving."), default=True, untried=False),
  Feature("WhiskersLightsOff", Place.ALERTS, tr_noop("Headlights Are Off"), tr_noop(
    "Warns with a sound when you drive in the dark with the headlights off or with only the parking lights on, and again every two minutes. It can't " +
    "switch them on."), default=True),
  Feature("WhiskersLinesHidden", Place.ALERTS, tr_noop("Lane Lines Hard to See"), tr_noop(
    "Near freezing: warns with a sound when WhiskersPilot steers above 24 mph and hardly sees the lane lines, as on a road covered with snow, and again " +
    "every 5 minutes. Without lines it can leave the lane, so steer yourself there. It doesn't notice every such moment."), default=True),
  Feature("WhiskersAttentionCheck", Place.ALERTS, tr_noop("Are You There?"), tr_noop(
    "Asks when WhiskersPilot has been on for this long and you haven't touched the wheel, a pedal or a button, and then asks you to take over. " +
    "Touch the wheel to answer. No camera is involved."),
    default=0, choices=((0, tr_noop("Off")), (10, tr_noop("10 min")), (30, tr_noop("30 min")), (60, tr_noop("1 h")))),

  Feature("WhiskersSpeedChime", Place.ALERTS, tr_noop("Chime Over the Speed Limit"), tr_noop(
    "One chime when you have been this much over the speed limit for a few seconds. The limit comes from the map or the car, and either can be wrong."),
    default=0, choices=((0, tr_noop("Off")), (5, tr_noop("5 mph")), (10, tr_noop("10 mph")))),
  Feature("WhiskersChimeStyle", Place.ALERTS, tr_noop("Engage and Disengage Chimes"), tr_noop(
    "The sound for turning WhiskersPilot on and off. Soft is two gentle notes, up for on and down for off. With Off you hear nothing, also when you " +
    "brake or cancel or the car's own cruise control ends, so look at the screen. Warnings always sound, and so does WhiskersPilot ending by itself."),
    default="current", choices=(("current", tr_noop("Current")), ("soft", tr_noop("Soft")), ("off", tr_noop("Off")))),
  Feature("WhiskersChimeVolume", Place.ALERTS, tr_noop("Engage and Disengage Volume"), tr_noop(
    "How loud these two chimes are, if they are on. Off Only keeps just the one for turning off. Warnings always keep their full volume."),
    default="normal", choices=(("normal", tr_noop("Normal")), ("quiet", tr_noop("Quiet")), ("off_only", tr_noop("Off Only")))),
  # *** Screen ***
  Feature("WhiskersBlindSpotMarks", Place.SCREEN, tr_noop("Blind Spot Marks"), tr_noop(
    "A mark at the edge of the screen while a car is in your blind spot, stronger when you signal that way."), default=True, untried=False),
  Feature("WhiskersLeadMarker", Place.SCREEN, tr_noop("Distance to the Car Ahead"), tr_noop(
    "Shows the distance to the car that WhiskersPilot follows, and whether the radar measured it or the camera estimated it."), default=True, untried=False),
  Feature("WhiskersSpeedLimitSign", Place.SCREEN, tr_noop("Speed Limit"), tr_noop(
    "Shows the speed limit from the map or from the car's own navigation. WhiskersPilot changes its speed for it only with Set Speed " +
    "Follows the Limit. The map can be " +
    "wrong or out of date."), default=True, untried=False),
  Feature("WhiskersOutsideTemp", Place.SCREEN, tr_noop("Outside Temperature"), tr_noop(
    "Shows the temperature that the car measures, in blue when it is close to freezing."), default=True, untried=False),
  Feature("WhiskersTirePressure", Place.SCREEN, tr_noop("Tire Pressure"), tr_noop(
    "Shows which tire is low, and nothing while all four are fine."), default=True),
  Feature("WhiskersStopColors", Place.SCREEN, tr_noop("Path Shows Slowing and Stopping"), tr_noop(
    "The path on the road turns amber while WhiskersPilot slows down, and striped red when it is going to stop or brakes hard. It shows only when " +
    "WhiskersPilot controls the speed."), default=True, untried=False),
  Feature("WhiskersSlowingReason", Place.SCREEN, tr_noop("Why It Slows Down"), tr_noop(
    "Says below your speed what WhiskersPilot slows down for: a curve, a stop sign, the car ahead. It says nothing when the driving model brakes by " +
    "itself, which doesn't tell why."), default=True, untried=False),
  Feature("WhiskersKnownRoad", Place.SCREEN, tr_noop("Known Road"), tr_noop(
    "On a road that this car remembers, a small sign says how often it was driven, and what comes next: a usual stop, a tight curve or rough road. Needs " +
    "Learn the Roads You Drive."), default=True),
  Feature("WhiskersSteeringBar", Place.SCREEN, tr_noop("Steering Effort"), tr_noop(
    "A bar at the bottom shows how much of the car's steering WhiskersPilot is using. When it is full, be ready to steer."), default=True, untried=False),
  Feature("WhiskersStoppedTimer", Place.SCREEN, tr_noop("Time at a Stop"), tr_noop(
    "Shows under your speed how long you have been standing, after five seconds. Not in park or reverse, and not in the first minute of a drive."),
    default=True, untried=False),
  Feature("WhiskersSideView", Place.SCREEN, tr_noop("Side Window on Your Turn Signal"), tr_noop(
    "Shows the side window as the cabin camera sees it while your turn signal is on. It is no blind spot check: look over your shoulder."), default=True),
  Feature("WhiskersNightScreen", Place.SCREEN, tr_noop("Calm Night Screen"), tr_noop(
    "When it is dark, the camera picture fades to a dark screen with the path, the car ahead, your speed and directions. Alerts stay as bright as " +
    "ever and bring the picture back at once, and so do your turn signal, a turn on your route and a tap on the screen."), default=True),
  Feature("WhiskersDayBrightness", Place.SCREEN, tr_noop("Brightness by Day"), tr_noop(
    "How bright the screen is while you drive by day. Auto follows the light outside. Dim is hard to read in the sun."),
    default=0, choices=((0, tr_noop("Auto")), (50, tr_noop("Dim")), (75, tr_noop("Medium")), (100, tr_noop("Full")))),
  Feature("WhiskersNightBrightness", Place.SCREEN, tr_noop("Brightness at Night"), tr_noop(
    "How bright the screen is while you drive in the dark. Auto is the darkest that the display does well. Dimmer darkens everything a little more, " +
    "alerts too."), default=0, choices=((0, tr_noop("Auto")), (18, tr_noop("Dimmer")), (45, tr_noop("Brighter")), (65, tr_noop("Bright")))),
  Feature("WhiskersLargeText", Place.SCREEN, tr_noop("Larger Text While Driving"), tr_noop(
    "Speeds, distances, directions and alerts on the driving screen are about a quarter larger, where they fit."), default=True, untried=False),

  # *** Navigation ***
  Feature("WhiskersStartScreen", Place.NAVIGATION, tr_noop("Where To? Before You Drive"), tr_noop(
    "When the car is on and hasn't been driven yet, half of the screen asks where to go: Search, Use Phone, Home and Work. It makes room for the road " +
    "as you pull away, and comes back the next time you switch the car on."), default=True, untried=False),
  Feature("WhiskersMapInfo", Place.NAVIGATION, tr_noop("Road Details from the Map"), tr_noop(
    "Reads speed limits, stop signs, traffic lights and curves from the map on this device. The speed limit, the stop warning and the curve slowdown need " +
    "it. It needs a map details file, see docs/whiskerspilot/MAP-DETAILS.md, and does nothing without one. The map can be wrong or incomplete."),
    default=True, untried=False),
  Feature("WhiskersLearnStops", Place.NAVIGATION, tr_noop("Learn Stop Signs"), tr_noop(
    "Remembers where you came to a full stop at a crossing that the map isn't sure about. After the second time it counts as a stop sign. If the " +
    "car slows down for one that isn't there, press the gas: it learns that too. The places stay on this device."),
    default=True, next_drive=True, untried=False),
  Feature("WhiskersSpokenDirections", Place.NAVIGATION, tr_noop("Spoken Directions"), tr_noop(
    "Says the next turn out loud. An alert always goes first."), untried=False),
  Feature("WhiskersPhoneShare", Place.NAVIGATION, tr_noop("Places Shared from Your Phone"), tr_noop(
    "Accepts a place that you share from Google Maps, Apple Maps or another app. The link is opened on this device to find out where it leads."),
    default=True),
  Feature("WhiskersTailnetPage", Place.NAVIGATION, tr_noop("Phone Page Away from Home"), tr_noop(
    "Also answers your own devices on your Tailscale network, not only those on the same Wi-Fi.")),
  Feature("WhiskersRoadConditions", Place.NAVIGATION, tr_noop("Roadwork and Weather"), tr_noop(
    "Shows roadwork and severe weather on the way. Your rough position goes to the National Weather Service, and the roadwork list comes from your " +
    "state's public feed.")),
  Feature("WhiskersCancelButtonRoute", Place.NAVIGATION, tr_noop("Hold Cancel to End the Route"), tr_noop(
    "Hold the cruise control's cancel button on the steering wheel for 5 seconds to end navigation. A short press only cancels cruise, as always. " +
    "Holding it cancels cruise too."), default=True),
  Feature("WhiskersContinueTrip", Place.NAVIGATION, tr_noop("Continue Your Trip After a Stop"), tr_noop(
    "When you switch the car off on the way, as at a gas station, the route is back when you switch it on again within 90 minutes, and the screen says so. " +
    "Not when you had nearly arrived or had ended the route yourself."), default=True),
  Feature("WhiskersUsualRoutes", Place.NAVIGATION, tr_noop("Prefer Roads You Really Take"), tr_noop(
    "Uses your own recorded way to a place you often drive to, instead of the router's. The routes stay on your devices."), default=True),
  Feature("WhiskersRoadMemory", Place.NAVIGATION, tr_noop("Learn the Roads You Drive"), tr_noop(
    "Remembers every road this car drives: where it stops, how it takes the curves, rough spots, and where WhiskersPilot was slow or cut a corner. It gets " +
    "better with each drive and needs no destination. The stop warning then knows your usual stops too. It stays on this device, without names or times."),
    default=True),
  Feature("WhiskersBypassLanes", Place.NAVIGATION, tr_noop("Use Bypass Lanes at Intersections"), tr_noop(
    "Where a short road cuts the corner next to an intersection, the route takes it instead of going through the middle. Routers sometimes leave these " +
    "out. It needs a map details file, and the router has to agree that the way is no longer."), default=True),
  Feature("WhiskersLiveTraffic", Place.NAVIGATION, tr_noop("Live Traffic"), tr_noop(
    "Asks Mapbox every few minutes how long the rest of the way takes in today's traffic, which sends it your position. Reroute also takes a way that " +
    "saves at least 3 minutes and a tenth of the time, never close to a turn and never instead of a way you chose. It needs a Mapbox token."),
    default="time", choices=(("off", tr_noop("Off")), ("time", tr_noop("On")), ("reroute", tr_noop("Reroute"))), untried=False),
  Feature("WhiskersMapboxMap", Place.NAVIGATION, tr_noop("Mapbox's Map Where Yours Ends"), tr_noop(
    "Past the edge of the offline map, or without one, the map comes from Mapbox while there is a connection. It needs a Mapbox token, and Route " +
    "Provider on Auto or Mapbox. It tells Mapbox which part of the map you see."), default=True),
  Feature("WhiskersOfflineSearch", Place.NAVIGATION, tr_noop("Search Without a Connection"), tr_noop(
    "Finds businesses, sights and towns in the places file on this device, by name or by kind, such as gas or coffee, also with a weak signal or none. " +
    "Addresses come from the map details file when the online search doesn't answer. Both only know what OpenStreetMap has."), default=True),
  Feature("WhiskersFastGps", Place.NAVIGATION, tr_noop("Faster GPS Start"), tr_noop(
    "While parked on Wi-Fi, downloads the orbit data of the GPS satellites from Qualcomm, whose chip is in the 3X, so that the first position comes " +
    "sooner. Qualcomm sees your internet address, and nothing else is sent. The first time it needs a restart of the device.")),
  Feature("WhiskersVoiceCommands", Place.NAVIGATION, tr_noop("Voice Commands"), tr_noop(
    "Listens for \"Whiskers\" and a few commands, such as \"take me home\", once the recognizer below is downloaded. Everything is understood " +
    "on this device, and listening keeps and sends nothing."),
    next_drive=True),

  # *** Drives ***
  Feature("WhiskersCloud", Place.DRIVES, tr_noop("Your Own Cloud"), tr_noop(
    "Copies your drives to your own WhiskersCloud server while the car is parked. Nothing goes to comma. It needs an address and a token, see " +
    "docs/whiskerspilot/CLOUD.md."), default=True, untried=False),
  Feature("WhiskersCloudVideo", Place.DRIVES, tr_noop("What the Cloud Gets"), tr_noop(
    "Auto: full on unmetered Wi-Fi, such as at home, and small on cellular, metered Wi-Fi or a phone's hotspot. Small is the short log and the " +
    "small road video, about 150 MB an hour. Full adds the full logs and videos, over 10 GB an hour; the server only has room for the newest hour or two."),
    default="auto", choices=(("auto", tr_noop("Auto")), ("small", tr_noop("Small")), ("full", tr_noop("Full"))), untried=False),
  Feature("WhiskersCloudCellular", Place.DRIVES, tr_noop("Cloud over Cellular"), tr_noop(
    "Also copies while the device has no Wi-Fi: about 150 MB for each hour of driving. If you choose Full above, it is more than 10 GB."),
    default=True, untried=False),
  Feature("WhiskersBookmarkNotes", Place.DRIVES, tr_noop("Spoken Notes"), tr_noop(
    "After you tap the flag, a tone sounds and the next 20 seconds of sound are kept with the drive as a note, also while microphone recording is " +
    "off. Everybody in the car can be heard on it."), next_drive=True),
  Feature("WhiskersDriveSummary", Place.DRIVES, tr_noop("Summary After Each Drive"), tr_noop(
    "Shows how the last drive went on the home screen: time, distance, how much of it WhiskersPilot drove, take-overs, hard braking and warnings."),
    default=True, next_drive=True, untried=False),
  Feature("WhiskersAutoClip", Place.DRIVES, tr_noop("Keep Hard Moments"), tr_noop(
    "Keeps the video around a hard jolt, very hard braking, a warning or a sudden take-over for longer when the storage is full: up to an hour of " +
    "it. What you bookmarked or kept yourself always comes first."), default=True, next_drive=True),
  Feature("WhiskersWheelBookmark", Place.DRIVES, tr_noop("Bookmark with the Wheel"), tr_noop(
    "The lane-keeping button on the steering wheel marks the moment and keeps that part of the drive, like the flag on the screen. The car may also " +
    "switch its own lane keeping with it."), default=True),
  Feature("WhiskersBlindTest", Place.DRIVES, tr_noop("Blind Comparison"), tr_noop(
    "Picks one of two comfort settings for each drive without telling you, and asks for a thumb up or down afterwards. The result shows after every " +
    "ten rated drives. Distance compares the Relaxed personality's two following distances and only counts drives made in Relaxed " +
    "from start to end, Stops compares Smoother Stops off and on. Both need WhiskersPilot's gas and brake."),
    default="", choices=(("", tr_noop("Off")), ("gap", tr_noop("Distance")), ("stops", tr_noop("Stops"))), parked=True),

  # *** Setup ***
  Feature("WhiskersSettingsBackup", Place.SETUP, tr_noop("Back Up Settings"), tr_noop(
    "Includes your settings and calibration in the copies on your computer and in your own cloud. Favorites and places only go to your computer. Keys " +
    "and tokens are left out."), default=True, untried=False),
  Feature("WhiskersSafeStart", Place.SETUP, tr_noop("Standard Settings After Failed Starts"), tr_noop(
    "If WhiskersPilot fails to start three times in a row, it starts with the standard settings, keeps yours aside and tells you."), default=True),
  Feature("WhiskersPhoneSettings", Place.SETUP, tr_noop("Settings on the Phone Page"), tr_noop(
    "Lets a paired phone change the switches in these tabs, those under Driving only while the car is off. Tokens, the microphone, access from " +
    "other networks, lane changes, driver monitoring, Stronger Emergency Braking and comma's servers stay here."),
    default=True, untried=False),
  Feature("WhiskersShutdownHours", Place.SETUP, tr_noop("Shut Down When Parked"), tr_noop(
    "How long the 3X stays on after you park. It always shuts down before the car's battery gets low. A copy of your drives that is running keeps it " +
    "on, but a short time leaves less room to start one."), default=30, untried=False,
    choices=((1, tr_noop("1 h")), (3, tr_noop("3 h")), (8, tr_noop("8 h")), (30, tr_noop("30 h")))),
  Feature("WhiskersWifiCheck", Place.SETUP, tr_noop("Skip Wi-Fi Without Internet"), tr_noop(
    "Checks once a minute whether the Wi-Fi reaches the internet, by asking Google or Cloudflare for an empty page. If it needs a sign-in first or has " +
    "no internet, navigation and the cloud use cellular until it works, and the screen says when a sign-in is needed."), default=True),
  Feature("WhiskersDriveGuard", Place.SETUP, tr_noop("No Access While Driving"), tr_noop(
    "Out of Park, turns off SSH and ADB and ends everything that came in through them, so that no copy or script can slow down driving. In Park, " +
    "or with the car off, both work as set. With Your Own Cloud, your server hears when you set off and when you park."),
    default=True),
  Feature("WhiskersHealthPage", Place.SETUP, tr_noop("Health Page"), tr_noop(
    "One page on your phone that says whether all is well: storage, temperature, version, errors, GPS and the last copy."), default=True),
)
BY_PARAM = {feature.param: feature for feature in FEATURES}


def of(place: Place) -> list[Feature]:
  return [feature for feature in FEATURES if feature.place == place]


def value(params: Params, param: str) -> Value:
  """The setting in use: what was chosen, if it is one of the choices, and the default otherwise. Never on while it waits for something."""
  feature = BY_PARAM[param]
  if feature.waits_for:
    return feature.default
  if isinstance(feature.default, bool):
    chosen = params.get(param)
    return feature.default if chosen is None else bool(chosen)
  chosen = params.get(param)
  return chosen if chosen in [choice for choice, _ in feature.choices] else feature.default


def on(params: Params, param: str) -> bool:
  return bool(value(params, param))


def settings(params: Params) -> dict[str, Value]:
  """All of them, for the drive's record."""
  return {feature.param: value(params, feature.param) for feature in FEATURES}
