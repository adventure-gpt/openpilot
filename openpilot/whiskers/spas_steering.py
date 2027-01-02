"""Steering the 2020 Sonata by angle: parking steering messages (SPAS11) instead of torque (WhiskersPilot). On by default, WhiskersSpasSteering.

The angle of openpilot's path is asked for in state 5, after a handshake that the power steering has to answer step by step. The usual torque steers whenever
angle steering doesn't: before the handshake, in a bend that has begun, with the driver's hand on the wheel, after the power steering has said no. So a power
steering that takes no angle, or none at speed, leaves a car that steers as it always did.

State 7 lets go. The power steering stays at 7 then, and refuses a new request (0): shown in Park, 2026-12-31. The parking steering of an older Hyundai fork
answers 7 with 3, "get ready again", and goes on with 4 and 5. That is what is done here. If this one doesn't take that, torque steers until the car is
switched off. Nobody had tried torque after a 7 either, so it is watched: the car says whether it takes it (CF_Mdps_ToiActive). If not, openpilot
disengages and tells the driver.

The power steering only takes an angle while the engine computer's 0x366 says 0 km/h (it refused at 3 and at 12 to 69 km/h, 2026-12-31). So it is told 0
while the car rolls, from just before it is asked until angle steering ends for whatever reason. The real messages go on, so it hears both in turn. Until home23
each 0 was sent from here, 6 to 10 ms after the real one of every 10 ms, and on two drives it let go of the angle after 0.1 s at most. Since home24 only the
first one comes from here, and panda answers every real one itself. On route 4a it stayed at 5 for 39 s at 29 mph like that, but let go four times by itself.
Since home29 that answer goes before all else that panda has to send, and how long each one waited is measured: answer_wait.py. If it lets go, torque steers,
and it is asked again later, see "Coming back" below. The dash, the brakes and openpilot itself don't read
0x366. panda stops by itself with a 7, the brake, above its speed, and 0.2 s after this process.

It always steers by angle, on straight road too (Bryan, 2026-12-31, below 40 mph). Since home37 only up to 25, see "Coming back".
It doesn't go back and forth, and both ways only after half a second of straight road: whoever steers finishes the bend. Only at 45 mph the usual torque takes
over in a bend, too, and the driver is told. panda ends it at 47. Why not faster: two older Hyundai forks hand over at 41 and at 30 mph, one of them because
the wheel wobbles faster than that, and no bend taken faster needs that much steering. Whether it wobbles here, and from what speed on, is measured:
wobble.py.

WhiskersSpasOnlyTight (on by default) is for the speeds above ALWAYS_BELOW at which it may still begin. Since home26 there are none, and the setting changes
nothing. Until home25 those were 30 to 41 mph: the usual
torque steers, and the angle is asked for when the driving model's path needs 40 % of what torque can do in the next 4 s. That is low because the model shows a
bend too wide while it is ahead: in the simulator 0.40 to 0.55 of a bend that needed 0.75. That is while the road is still straight, so
it steers before the turn begins. A turn that came without notice stays with torque: nobody hands over in a bend. It goes back to torque once the path has
needed less than 25 % for 1.5 s, on straight road. Every handback is a state 7, so whether the power steering is ready again after it counts at every turn.
Any error in here ends angle steering for the drive, and torque goes on.

A hand on the wheel only pauses it: state 7 at once, and it asks again by itself 0.4 s after the hand is gone, from wherever the wheel is then, slowly at
first. In a bend only if this power steering has been ready again after a 7 before (againWorks, kept between drives): a handshake that fails costs 0.3 s of
steering and the time that torque takes to come back. Not while the wheel is turned further than the path either, as on the way out of a turn: torque
straightens it. Brake and Cancel end it, and nothing is resumed after them. If torque
can hold the rest of the bend, it finishes it, because nothing steers during the handshake.

Slow corners take 200 to 480 degrees at the wheel, and a driver turns it back with up to 360 per second. So the range and the rate go by speed (home28):
450 degrees up to 8 mph, then less and less, 200 from 15 mph on. 200 degrees per second up to 12 mph, 120 from 15 mph on. Above that nothing changes:
there the limit for sideways acceleration, 3.6 m/s^2, allows 182 degrees at 16 mph, 120 at 20 and 58 at 30. Both belong together: with all of the range and
120 per second the car turned over 1 m too far to the inside in 13 of 29 recorded corners (home24: up to 34 m), which is why home25 to home27 stopped at 200
degrees and ran wide in 24 of them. Nobody knows yet whether the motor does 200 per second: 125 was asked on the car, and the wheel followed 0.09 s later. So
see_motor() measures it in every turn. It begins to straighten the wheel as early as that speed needs, earlier with a slow motor, and doesn't ask for much more
than it does. If the power steering lets go while it is asked for more than 120, the rest of the drive is at 120, and after the second time every drive is. It
tells the driver to steer whenever the wheel can't be where the path wants it.

It also begins with the wheel already turned far, as long as the car takes less than 0.5 m/s^2 sideways: a turn from a stop.

While it steers, the torque sensor swings 10 times a second, by up to 446 to both sides, and 150 count as a hand: on its first drive both pauses "by a hand"
were that. A hand pushes to one side, so see_hand() takes the mean over one such swing, 80 at most on that drive.

Until home40 that mean had to be over 150, as for the usual torque. But torque gives way bit by bit from 50 on, and angle steering not at all until it lets go:
too stiff (Bryan, 2027-01-01). So since home41 a mean of 100 is enough while it steers by angle (WhiskersSpasLightTouch, on by default), see light_touch(). Not
if the sensor also went to the other side, as in the wheel's own swing, and not while the wheel turns fast by itself: what it takes to speed it up and to slow
it down shows on the sensor, up to 142 in the tests from lock to lock. There it stays at 150. Nor is it asked while such a hand is on the wheel: it would let go
at once again. panda's own limit, 200 in all of its last samples, is as before.

In the last meters of a stop the wheel is held where it is, unless a turn is known (last_meters.py) or that would put the car HELD_OFF beside the path.

However it begins, what is between the wheel and the path then goes away softly.

It begins with a foot on the gas as without one, also when the driver pulls away from a stop (Bryan, 2026-12-31). Torque steers until the handshake begins.
So a tap on the gas at a red light makes it steer along the path, too. The brake or a hand ends that.

Torque can't be there already when angle steering ends in a bend by itself: panda never lets both through, and torque rises from 0 by 3 or 4 of 384 every 10 ms.
So what would end it without need is kept away (vehicleParameters may be missing for a second), the 7 goes out in the same step, and the driver is told at once.
When the power steering itself has let go (it says 7 then, 2026-12-31), the first torque message may already hold most of what the bend needs
(WhiskersSpasTorqueBegins, panda's hyundai_torque_begins). From there on it rises as slowly as always. If panda refuses, it begins at 0.
panda allows one such message, within 0.2 s, and one of the four times on 2027-01-01 the power steering said 13 ms after the 7 that it takes no torque, for
40 ms: openpilot lets go for that long, and the message would have been wasted. So it waits for 0.02 s whether that comes, and begins after it if it does.
How this power steering takes such a first message is not known: it has taken up to 384 at once after the pauses of two messages above 90 degrees,
without a fault.
too_tight.py warns of a bend that torque won't be able to finish, before it begins.

Coming back. Until home32 two times of letting go ended angle steering for the whole drive. home33 and home34 waited for 20, 40, 60, 90 and 120 s, and on
0000004f three of four tight turns fell into such a wait. Since home35 it is asked again 0.5 s after it has let go, as soon as the road is straight for the
next 0.5 s. Only if it doesn't hold for 2 s does the wait grow, up to 8 s. Ten times no to the handshake in a row, or 20 times
of not holding, end it for the drive. From the third one in a row on
it may well fail again, and is only asked where the path is straight for 1.5 s. After a no to the handshake it waits for 2 s at least. How soon after letting
go by itself the power steering takes a new request: 0.7 s was enough seven times of seven on 00000051. After a 7 from here, too.
Not in a bend: nothing steers during the handshake, and the wheel springs back with about 100 degrees per second. At 30 mph panda refuses an angle that
changes so fast (0000004f, 398 s: nothing steered for 0.3 s). So torque finishes the bend. Right after a hand it is still done, below 18 mph and if torque
can't hold it.
A fault of its own (the lamp, or "no torque") is more than letting go. All seven on the road came 5.01 s after the first 0, or 5.01 s after the dash's speed
(0x4F1) had passed 25.5 mph if that was later, and were gone after 0.08 s. So it checks the speeds against each other, and above 25 mph it isn't
steered by angle for longer, see CHECKED_FROM. The dash counts because it shows up to 3 mph more than the wheels while the car brakes. Below that 24 s
had no fault. Home35's "up to 31 mph" was wrong: three came at 26 to 30 mph on 00000051, and the third
one ended it for that drive. So since home37 it always steers by angle up to 25 mph only. From there to 36 it does short bends that torque can't hold, begins
right before them, and lets go after 4.4 s at the latest. After that the steering has to hear the true speed for a while: 1.2 s were enough. A bend that
lasts longer stays with torque, and too_tight.py says it: torque begins at 0 when angle steering ends from here, and the car would run wide in mid-bend.
And when it lets go without a fault is known now: speed_clock.py. It isn't asked while that is about to happen, and at once when it is over.
If there is one all the same it waits for 10 s, and above 25 mph it isn't asked any more in this drive. The third one ends it, and so does any that lasts
for a second while the car moves: in 78 recorded drives none did. If a hand comes with the letting go, it was the hand, which pauses it as always.
WhiskersSpasReturns (on by default): without it the second time ends it for the drive. The driving screen shows why it doesn't steer by angle: see_why().

WhiskersSpasSpeedOne (off by default) is a question to the power steering: does 1 km/h instead of 0 keep its fault after 5 s away, or the real speed every 9th
or 19th time? speed_steps.py has the steps. An older Hyundai fork said 1, and steered by angle at up to 41 mph. So on straight road at 28 to 34 mph it is
steered by angle for 12 s, with 1 km/h in panda's answers once it steers. It begins at 0 as always: nobody has seen it begin at more, but it went on for 15 s at
a true 1 to 6 km/h (00000036). If it says no, that is its usual fault after 5.01 s, here where nothing has to be steered. After one fault it is never tried
again. The setting alone begins nothing: somebody else may drive the car, so every time it is switched on, the driver says yes on the screen first
(selfdrive/ui/whiskers/overlays/speed_test.py). Nothing else uses 1 km/h or leaves answers out. The result is speedOne in WhiskersSpasResult.
The clock has to be far from where the real speed is read
anyway: on 0000004a there was no fault in 39 s at 29 mph, for most of them with the clock there. Why isn't known, so one time without a fault proves nothing.

On time. openpilot asks for the curvature that the car needs in lateralDelay seconds: 0.4 here, because torque takes that long to turn the car (0.4 to 0.5 s in
56 recorded stretches). The wheel has an angle after 0.14 s. So until home40 the car turned in 0.27 s too early whenever it was steered by angle, 2.3 m at
19 mph, and out of a bend as well. Without lane lines the driving model hardly corrects a car that is off to one side: with the real model on recorded video
that grew to 2.5 m toward the inside of the next bend, and the driver of 00000054 pulled it back twice. With WhiskersSpasOnTime (on by default) the angle
waits until it is due: on_time(). Torque takes over with what openpilot asks for now, as always.
Telling the model the shorter delay instead helped only half as much: what it asks for hardly changes.
It doesn't wait where the motor needs the time: a tight corner takes 200 degrees and more, and every later start made the car run wide there (home36).

panda checks by itself: hyundai_spas_tx_allowed and hyundai_false_speed_allowed in opendbc's safety/modes/hyundai.h.
What happened, by speed: WhiskersSpasResult.
"""
import math
from collections import deque
from types import SimpleNamespace

from opendbc.car import DT_CTRL
from opendbc.car.can_definitions import CanData
from opendbc.car.hyundai.values import allow_spas_test
from opendbc.car.lateral import AngleSteeringLimitsVM, apply_steer_angle_limits_vm, get_max_angle_vm
from opendbc.car.vehicle_model import VehicleModel
from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.answer_wait import AnswerWait
from openpilot.whiskers.path_load import path_load
from openpilot.whiskers.speed_clock import SpeedClock
from openpilot.whiskers.speed_steps import SpeedSteps
from openpilot.whiskers.wobble import Wobble

ON, ONLY_TIGHT, RESULT = "WhiskersSpasSteering", "WhiskersSpasOnlyTight", "WhiskersSpasResult"
TORQUE_BEGINS, RETURNS, SPEED_ONE = "WhiskersSpasTorqueBegins", "WhiskersSpasReturns", "WhiskersSpasSpeedOne"
# until the car is switched off: card says that there is a trial to do, and the screen that the driver has said yes to it
SPEED_ASKS, SPEED_TODAY = "WhiskersSpasSpeedAsks", "WhiskersSpasSpeedToday"
ON_TIME, LIGHT_TOUCH = "WhiskersSpasOnTime", "WhiskersSpasLightTouch"

SPAS11, MDPS11, EMS_366, LKAS11, CLU11 = 0x390, 0x381, 0x366, 0x340, 0x4F1
SENT, BLOCKED = 128, 192             # what panda adds to the bus of a message it sent, or refused

MAX_ANGLE = 450.0                    # degrees at the wheel, a bend of 5.5 m. panda: 450, the lock is at about 474. Reached at 3 to 5 mph on the car
FAST_ANGLE = 200.0                   # the most from FAST_RANGE on. There the limit for sideways acceleration is lower than that anyway
FULL_RANGE, FAST_RANGE = 8 * CV.MPH_TO_MS, 15 * CV.MPH_TO_MS  # all of it up to here, then less and less
SOON, MAX_ACCEL = 0.5, 4.0           # s, and m/s^2: pulling away, the range shrinks faster than the wheel may turn. So it goes by the speed that is coming
LIMITS = SimpleNamespace(ANGLE_LIMITS=AngleSteeringLimitsVM(MAX_ANGLE), STEER_STEP=2)
RATE = 120.0                         # degrees per second. panda: 125. Shown on the car at 5 mph: 125, and the wheel followed it 0.09 s later
QUICK_RATE = 200.0                   # the same for slow corners, where a hand does 200 to 360. panda: 205 below 15 mph. Never tried on the car
MAX_QUICK_FAILED, AFTER_QUICK = 2, round(0.5 / DT_CTRL)
QUICK_UNTIL, USUAL_FROM = 12 * CV.MPH_TO_MS, 15 * CV.MPH_TO_MS
NOW, AHEAD = 0.2, 3.0                # s of the model's path: where the wheel is asked to be now, and how far it looks for the way back
ANSWERS = 0.14                       # s from openpilot's curvature to the car's, by angle. Measured on 00000054, 39 s
USUAL_DELAY, MOST_WAIT = 0.3, 0.3    # s: what openpilot asks ahead for while nobody says, and the longest wait
WAITS_FROM, WAITS_ALL = 10 * CV.MPH_TO_MS, 13 * CV.MPH_TO_MS  # below it turns from a stop and into driveways
GENTLE, TIGHT = 90.0, 130.0          # degrees at the wheel, now or in the next 3 s: all of the wait, and none
BACK_SHARE = 0.9                     # of the rate, with which it expects the wheel to come back
SLOWEST, MORE = 50.0, 1.1            # never believed to be slower, and so much faster than last seen is asked for
SHOWN_RATE = 125.0                   # degrees per second that the wheel has followed on the car. Not known above that, so it is measured in every turn:
PULLS = 12.0                         # degrees that the wheel has to be behind for so long...
PULLS_FOR = round(0.3 / DT_CTRL)
RATE_OVER = round(0.2 / DT_CTRL)     # ...for its speed over this time to be the motor's
EARLY, SLOW_EARLY = 0.5, 1.0         # of what the wheel would come back too late. With a quick motor all of it turned in no less often, and ran wider.
SLOW_MOTOR, QUICK_MOTOR = 140.0, 175.0  # With a slow one it halves how often the car ends up over 1 m too far inside
MODEL_KEPT = round(0.2 / DT_CTRL)
COMES_ALONG = 70.0                   # degrees per second toward the angle asked for: that is following, too. How fast the motor is while rolling is unknown
COMES_FOR = round(0.1 / DT_CTRL)
OFF_PATH = 2.0                       # times what the wheel may be behind: it can't be where the path wants it
OFF_PATH_FOR = round(0.2 / DT_CTRL)
# what is sent, and what the power steering has to say then
FIRST = ((0, (2, 3, 4, 5)), (3, (3,)), (4, (4,)), (5, (5,)))
AGAIN = ((3, (3,)), (4, (4,)), (5, (5,)))  # from 7
FAILED = ((2, (2,)), (3, (3,)), (4, (4,)), (5, (5,)))  # from 6 and 8, as the fork
STEP_MIN, ASK_MAX = round(0.03 / DT_CTRL), round(0.3 / DT_CTRL)  # the whole handshake took 0.16 s on the car. Nothing steers meanwhile
LEFT = round(0.04 / DT_CTRL)         # out of state 5 for longer than that: it doesn't steer any more. At 7 it has let go, that counts at once
BEGIN_TORQUE = 0.75 * 384 / 2.96     # of 384, per m/s^2 sideways that the wheel was held at. panda: 0.85
BEGIN_MAX = 280                      # panda: 300
BEGIN_WAIT = round(0.02 / DT_CTRL)   # after the power steering has let go: a fault of it came 0.016 s later. Nothing but 0 is asked for until then
BEGIN_UNTIL = round(0.15 / DT_CTRL)  # panda: 0.2 s. With the fault of 2027-01-01 openpilot steered again after 0.063
CANCEL_MIN, CANCEL_MAX = round(0.1 / DT_CTRL), round(1.0 / DT_CTRL)
MAX_BEHIND = 20.0                    # degrees between the angle asked for and the wheel's, for 0.3 s. With speed less: what 0.5 m/s^2 sideways takes
MIN_BEHIND = 3.0
BEHIND_ACCEL = 0.5
MAX_AHEAD = 5.0                      # degrees more than that are never asked for. panda: 30
BEHIND = round(0.3 / DT_CTRL)
MAX_BLOCKED = 3                      # messages that panda refused, in one go at steering
HANDS_OFF = round(1.0 / DT_CTRL)     # before it steers again
MAX_REFUSED = 3                      # per start of the car. Torque after that
WAIT_AFTER_REFUSED = round(5.0 / DT_CTRL)
AGAIN_AFTER = (0.5, 0.5, 0.5, 1, 2, 4, 8)  # s after it has let go or said no, by how often in a row. The last one from then on
MAX_IN_A_ROW = 20                    # it never holds: off for the drive
MAX_NO = 10                          # times in a row that it says no to the handshake: off for the drive. Each costs 0.3 s of steering
AFTER_NO = 2                         # s at least after it has said no to the handshake: that costs 0.3 s without torque, and letting go at once only 0.15
MAX_WITHOUT_RETURNS = 2              # in a drive, without WhiskersSpasReturns
MAKES_UP = round(60.0 / DT_CTRL)     # of steering by angle, for one of panda's refusals
WORKS = round(2.0 / DT_CTRL)         # steers for so long: it is back, and the next time of letting go is the first one again
CAREFUL = 3                          # so many in a row: then it may fail again, and is only asked where that doesn't matter
CALM_SOON, CALM_AHEAD = 0.5, 1.5     # s of straight path before it is asked again, and when it is careful. A failed start: 0.3 s without torque
FAULT_WAIT = 10                      # s after a short fault of the power steering. It said no after 0.2 s, and yes after 9.2 and more
MAX_FAULTS = 3                       # short ones
FAULT_STAYS = round(1.0 / DT_CTRL)   # a real one. On the road: 0.08 s at most
HOLDS_BELOW, HOLDS_UNTIL = 36 * CV.MPH_TO_MS, 38 * CV.MPH_TO_MS  # it may begin, and has to end on a straight road
CHECKED_FROM = 25.25 * CV.MPH_TO_MS  # from 25.5 mph on the dash the power steering ends it with a fault, 5.01 s after the first 0
SLOW_BELOW, SLOW_UNTIL = 25.1 * CV.MPH_TO_MS, CHECKED_FROM  # always by angle: also with a set speed of 25, which the dash shows as 24.9 to 25.1
MOST_ZEROS = round(4.4 / DT_CTRL)    # of steps with a 0 above CHECKED_FROM
SOON_OVER = round(3.0 / DT_CTRL)     # from then on torque takes over as soon as the bend is easy
EASY = 1.0                           # m/s^2 sideways
SAY_BEFORE = round(1.0 / DT_CTRL)
HEARS_TRUTH = round(1.3 / DT_CTRL)   # without a 0 until its 5 s begin anew. 1.18 s were enough on the road
SHORT_LOAD = 0.8                     # of what torque can do: above CHECKED_FROM only such bends. The model shows them too wide while they are ahead
SHORT_BEGINS, SHORT_ENDS = 1.2, 3.8  # s until the path bends, and until it is easy again. The handshake and the 0 before it take 0.3 s
TRIAL_FROM, TRIAL_BELOW = 28 * CV.MPH_TO_MS, 34 * CV.MPH_TO_MS  # on the dash: the trial with 1 km/h begins
TRIAL_SLOWEST = 26.5 * CV.MPH_TO_MS  # and goes on. Below 25.5 there is no check, and no fault would say nothing
TRIAL_ZEROS = round(12.0 / DT_CTRL)  # its fault comes after 5.01
TRIAL_CLOCK = (3.2, 6.5)             # ms, speed_clock.py: not between these. Wider than its BAD
TRIALS = 6                           # in a drive
GAP_WHEEL, GAP_SLOWEST = 9.0, 25.5 * CV.MPH_TO_MS  # degrees and the wheels' speed. panda leaves no answer out beyond 10 degrees, or below 25 mph
GAPS_SEEN = 0.8                      # of those expected. With less the trial says nothing
BETWEEN_TRIALS = round(30.0 / DT_CTRL)
MOVES = 1.0                          # m/s. At a stop, with the engine switched off and on, the lamp may be on for other reasons
JUDGE = round(0.15 / DT_CTRL)        # after it has let go: its fault came up to 0.02 s later, a hand on the torque sensor up to 0.08
AFTER_PAUSE = round(0.2 / DT_CTRL)
SILENT = round(0.3 / DT_CTRL)        # without MDPS11
ROLLING = 3.0                        # m/s
WALKING = 3.5                        # m/s, 8 mph
ALWAYS_BELOW, ALWAYS_UNTIL = 40 * CV.MPH_TO_MS, 43 * CV.MPH_TO_MS  # by angle whatever the road is, until home34. Now SLOW_BELOW comes first
TAKE_BELOW, GIVE_ABOVE = ALWAYS_BELOW, ALWAYS_UNTIL  # it may begin, and it ends on a straight road. Between the two whoever steers goes on
GIVE_ALWAYS = 45 * CV.MPH_TO_MS      # also in a bend
PANDA_MPH = 45                       # its name in SPAS_CAPS: 21 m/s, 47 mph
STRAIGHT = 0.5                       # m/s^2 sideways
STRAIGHT_FOR = round(0.5 / DT_CTRL)  # an S-bend is straight for a moment, too
STRAIGHT_AGAIN = round(0.1 / DT_CTRL)  # the same when it comes back, unless it is careful
ZERO_MISSING = round(0.03 / DT_CTRL)  # without a 0 from panda: it has to be begun
GAP_MISSING = round(0.05 / DT_CTRL)  # the same while panda leaves some out on purpose: 0.02 s, and a late step. It would refuse one in between
FALSE_FIRST = round(0.1 / DT_CTRL)   # it hears 0 km/h for that long before it is asked. Torque still steers. panda: 0.5 s for this and the handshake
HOLD_BELOW = 0.5                     # m/s. controlsd steers from 0.3 on
NO_TORQUE = round(0.5 / DT_CTRL)     # torque asked for, and the car says it doesn't take it
TELL = round(2.0 / DT_CTRL)
WARN = round(1.0 / DT_CTRL)
WARN_ABOVE = 2.0                     # m/s
START_LOAD, STOP_LOAD = 0.4, 0.25     # of what torque can do
SURE = 4                             # of the model's messages in a row, 0.2 s
QUIET = round(1.5 / DT_CTRL)         # without a need before it goes back to torque. Also after the model's last message
AFTER_TURN = round(1.0 / DT_CTRL)    # before it is asked for the next turn
FREE = round(0.4 / DT_CTRL)          # no hand on the wheel, before it goes on where the hand paused it
HAND = 150.0                         # STEER_THRESHOLD of this car
SWING = round(0.1 / DT_CTRL)         # the wheel's own swing on the torque sensor
RINGS_FOR = round(0.5 / DT_CTRL)     # and after it has let go
LIGHT_HAND = 100.0                   # of the 150 that count as a hand. While it steers by angle this is one, too: see light_touch()
OTHER_SIDE = 20.0                    # a light hand's push never goes further to the other side than that, in any sample of the mean
TURNS_FAST = 60.0                    # degrees per second of the wheel, or of the angle asked for, over the time of the mean
TURNED_FAST = round(0.2 / DT_CTRL)   # and for so long after it
SOFT_RATE, SOFT_GROWS = 20.0, 60.0   # degrees per second at first, and more of them every second, in which the wheel comes back to the path
SOFT_FOR = round(1.5 / DT_CTRL)
WALKING_GROWS = 200.0                # at walking pace the car hardly moves sideways yet, and a tight turn from a stop needs the wheel at once
RESUME_ACCEL = 2.5                   # m/s^2 sideways, as the wheel is. panda refuses angles a little above that
RESUME_FOR = round(2.0 / DT_CTRL)    # after the hand has gone: on 0000004f it was still meant to go on 38 s later, in another bend
BEND_BELOW = 8.0                     # m/s. Without torque the wheel springs back with 100 degrees per second, and at 30 mph panda refuses such a change
RESUME_OVER = 10.0                   # degrees that the wheel may be turned further than the path
TORQUE_HOLDS = 0.6                   # of what torque can do: it finishes such a bend after a hand
HELD_OFF = 0.4                       # m beside the path where it stands, if the wheel is held in the last meters of a stop. His own stops: 0.1
PARAMETERS_KEPT = round(1.0 / DT_CTRL)  # while it steers
CENTERED = 15.0                      # degrees at the wheel: the turn hasn't begun, or is over
STRAIGHT_ANGLE = 25.0                # degrees of the wheel, a bend of 90 m: for walking pace, where even a tight turn takes little sideways


def between(v: float, low: float, high: float, at_low: float, at_high: float) -> float:
  return at_low + (at_high - at_low) * max(0.0, min(1.0, (v - low) / (high - low)))


def most_angle(v: float) -> float:
  """Degrees at the wheel that are asked for at most, by speed"""
  return between(v, FULL_RANGE, FAST_RANGE, MAX_ANGLE, FAST_ANGLE)


def crc8(data: bytes) -> int:
  crc = 0xFF
  for byte in data:
    crc ^= byte
    for _ in range(8):
      crc = ((crc << 1) ^ 0x1D) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
  return crc ^ 0xFF


def spas11(state: int, angle: float, alive: int) -> CanData:
  raw = round(angle * 10) & 0xFFFF
  data = bytes([state & 0xF, raw & 0xFF, raw >> 8, 1 << 4, alive & 0xFF])
  return CanData(SPAS11, data + bytes([crc8(data + b"\0"), 0]), 0)


def false_speed(dat: bytes, one: bool = False) -> CanData:
  """The engine computer's real message, with 0 km/h in it. With 1 panda goes on at 0 until the power steering steers, and then at 1"""
  return CanData(EMS_366, dat[:5] + bytes([one]) + dat[6:], 0)


def create(CP, params):
  """For card, before anything reads CarParams. None if it's switched off, or for any other car"""
  if not params.get(ON, return_default=True) or not allow_spas_test(CP, PANDA_MPH):
    return None
  cloudlog.event("spas steering on")
  last = params.get(RESULT) or {}
  light = bool(params.get(LIGHT_TOUCH, return_default=True))
  return SpasSteering(CP, lambda result: params.put(RESULT, result), bool(params.get(ONLY_TIGHT, return_default=True)),
                      bool(last.get("againWorks")), last.get("motorRate"), last.get("quickFailed") or 0, bool(params.get(TORQUE_BEGINS, return_default=True)),
                      bool(params.get(RETURNS, return_default=True)), SpeedSteps(bool(params.get(SPEED_ONE, return_default=True)), last.get("speedOne")),
                      bool(params.get(ON_TIME, return_default=True)), light)


class SpasSteering:
  def __init__(self, CP, save=lambda result: None, only_tight=False, again_works=False, motor=None, quick_failed=0, torque_begins=True,
               returns=True, speeds: SpeedSteps | None = None, waits=False, light=True):
    self.save = save
    self.one = speeds or SpeedSteps()  # the trials with 1 km/h, kept between drives
    self.trial_gaps = 0              # the real speeds of this trial that had no answer
    self.trial = False               # this time by angle, or the one that is about to begin, is one
    self.trials, self.trial_wait = 0, 0  # in this drive, and steps until the next one
    self.said_yes = False            # the driver has said yes to trials, this time the car is on
    self.asks: bool | None = None    # what the screen was last told: there is a trial to do
    self.waits = waits               # WhiskersSpasOnTime
    self.due: deque[float] = deque(maxlen=round(MOST_WAIT / DT_CTRL) + 1)  # degrees at the wheel, as openpilot asked for them, the last one now
    self.begins = torque_begins
    self.returns = returns
    self.torque_begins = 0           # of 384, with its side: what torque may begin with in this step
    self.begin_with = 0              # the same, from when the power steering has let go until torque begins
    self.begin_age = 0               # steps since it has let go
    self.torque_refused = False      # by panda, a step or two ago: it has to begin at 0
    self.again_works = again_works   # whether the last request after a 7 was taken
    self.resume = False              # a hand has paused it
    self.free = 0                    # steps without a hand, not even a light one
    self.torques: deque[float] = deque(maxlen=SWING)  # the torque sensor's
    self.sensor = 0.0                # its last value
    self.light = light               # a light hand is enough: WhiskersSpasLightTouch
    self.turning: deque[tuple[float, float]] = deque(maxlen=SWING + 1)  # degrees: the wheel, and the angle asked for
    self.calm = 0                    # steps since either of them turned fast
    self.hand_has_it = False         # a hand has just ended angle steering: a light one goes on counting for as long as the wheel may swing
    self.rings = 0                   # steps
    self.soft = SOFT_FOR             # steps since it began to steer
    self.coming = False              # it is about to be asked
    self.parameters, self.parameters_age = None, 0
    self.ahead: list[tuple[float, float]] = []  # s from NOW on, and the angle of the model's path there, without offset
    self.ahead_age = 0               # steps
    self.off_path = 0                # steps
    self.wheel: deque[float] = deque(maxlen=COMES_FOR + 1)  # degrees, the last 0.1 s
    self.gap: float | None = None    # degrees from the path to where the hand left the wheel, and less and less of them
    self.held: float | None = None   # degrees, in the last meters of a stop
    self.let_go = False              # not at this stop any more
    self.wheel_accel = 0.0           # m/s^2 sideways, as the wheel is
    self.motor: float | None = motor  # degrees per second that the power steering's motor does, as last seen
    self.fastest, self.pulls = 0.0, 0  # of this pull, and its steps
    self.turned: deque[float] = deque(maxlen=RATE_OVER + 1)  # degrees at the wheel
    self.quick_failed = quick_failed  # times that the power steering has let go while it was asked for more than RATE, kept between drives
    self.quick = quick_failed < MAX_QUICK_FAILED  # false for the rest of the drive after the first time, and for good after the second
    self.since_quick = math.inf      # steps since it was asked for more than RATE
    self.only_tight = only_tight
    self.capacity = max(CP.lateralTuning.torque.latAccelFactor, 1.0)  # m/s^2 sideways at full torque
    self.load = 0.0                  # what the path ahead needs, 1.0 is all that torque can do
    self.tight = 0                   # of the model's messages
    self.quiet = QUIET               # steps
    self.need = False
    self.always = False              # slow enough to steer by angle all the time
    self.dash: float | None = None   # m/s, 0x4F1
    self.checked = False             # fast enough for the power steering to end it with a fault after 5 s
    self.short_bend = 0              # of the model's messages: one that torque can't hold is about to begin, and it is over in time
    self.zeros_heard = 0             # steps with a 0 while checked. Its 5 s
    self.since_any_zero = HEARS_TRUTH + 1  # steps, whoever sent it
    self.only_slow = False           # for the rest of the drive, after a fault while checked
    self.no_in_a_row = 0             # to the handshake
    self.clock: SpeedClock | None = SpeedClock()  # None after an error in it
    self.broken = 0                  # steps since an error in here
    self.VM, self.VM_limits = VehicleModel(CP), VehicleModel(CP)
    self.state = "off"               # off, ask, steer, cancel
    self.frame = self.alive = self.since = self.step = self.left = self.behind = self.blocked = 0
    self.answers = FIRST
    self.stat = self.lamp = -1
    self.silence = SILENT
    self.command = 0.0
    self.hands_off = 0
    self.refused = self.wait = 0
    self.used = False
    self.drops = 0                   # times that it let go or said no, in this drive
    self.in_a_row = 0                # the same, without having steered for long in between
    self.faults = 0                  # short ones of the power steering while it steered by angle
    self.again_in = 0                # steps until it may be asked at more than walking pace again
    self.returning = False           # since it has let go, until it steers
    self.why = "none"                # one of whiskersCarState.angleSteeringWhy: why it doesn't steer by angle now
    self.without: dict[str, float] = {}  # s of that, by reason
    self.good = self.steers_for = 0  # steps of steering by angle while rolling: since the last of them, and this time
    self.fault = 0                   # steps for which the power steering has had a fault, while the car moves
    self.judge = 0                   # steps until it counts that it has let go
    self.judged = (False, False, False)  # a dropout, with a fault, with a hand
    self.judges_trial: tuple[float, bool] | None = None  # a trial: s, and whether it had its gaps
    self.off_why = ""                # fault, dropouts or refused: off for the rest of the drive
    self.straight = 0                # steps
    self.told_zero = 0               # steps for which it has heard 0 km/h before it is asked
    self.since_zero = self.since_begun = ZERO_MISSING + 1  # steps since panda sent a 0, and since it was told to begin
    self.real_speed: bytes | None = None  # the engine computer's message of this step
    self.not_paused = 0
    self.no_torque = self.tell = self.warn = self.asked = 0
    self.counts = {"sent": 0, "blocked": 0, "fromOthers": 0, "falseSpeeds": 0, "falseSpeedsBlocked": 0, "torqueRefused": 0}
    self.events: list[dict] = []
    self.speeds: dict[str, dict] = {}
    self.wobble: Wobble | None = Wobble()  # None after an error in it
    self.zeros: AnswerWait | None = AnswerWait()  # the same

  # *** what the car says ***

  def read(self, can) -> None:
    self.silence += 1
    self.since_zero += 1
    self.since_begun += 1
    self.since_any_zero += 1
    self.real_speed = None
    self.torque_refused = False
    self.torque_begins = 0
    for address, dat, src in can:
      if address == MDPS11 and src == 0 and len(dat) == 8:
        v = int.from_bytes(dat, "little")
        self.stat, self.lamp = v >> 7 & 0xF, v & 3
        self.silence = 0
      elif address == SPAS11:
        self.counts[{SENT: "sent", BLOCKED: "blocked"}.get(src, "fromOthers")] += 1
        self.blocked += src == BLOCKED
      elif address == EMS_366 and src == 0 and len(dat) == 7:
        self.real_speed = bytes(dat)
        self.trial_gaps += 1
      elif address == EMS_366 and src in (SENT, BLOCKED):
        self.counts["falseSpeeds" if src == SENT else "falseSpeedsBlocked"] += 1
        if src == SENT:
          self.since_zero = self.since_any_zero = 0
          self.trial_gaps -= 1
      elif address == LKAS11 and src == BLOCKED:
        self.torque_refused = True
        self.counts["torqueRefused"] += 1
      elif address == CLU11 and src == 0 and len(dat) >= 3:
        shown = (dat[1] | (dat[2] & 1) << 8) * 0.5 + (dat[0] >> 6) * 0.125
        self.dash = shown * (CV.MPH_TO_MS if dat[2] & 2 else CV.KPH_TO_MS) if shown < 255 else None
    self.see_zeros(can)
    self.see_clock(can)

  def see_zeros(self, can) -> None:
    """Only measures, like see_wobble"""
    if self.zeros is None:
      return
    try:
      self.zeros.see(can, self.frame * DT_CTRL)
    except Exception:
      cloudlog.exception("spas answer wait failed")
      self.zeros = None

  def see_clock(self, can) -> None:
    """Without it, it is asked as often as before"""
    if self.clock is None:
      return
    try:
      self.clock.see(can)
    except Exception:
      cloudlog.exception("spas speed clock failed")
      self.clock = None

  def note(self, what: str, CS, **more) -> None:
    self.events = [*self.events, {"t": round(self.frame * DT_CTRL, 2), "what": what, "mph": round(CS.vEgo * CV.MS_TO_MPH, 1), "stat": self.stat,
                                  "angle": round(CS.steeringAngleDeg, 1), "command": round(self.command, 1), "hand": round(CS.steeringTorque),
                                  "load": round(self.load, 2),
                                  "clock": None if self.clock is None or self.clock.phase is None else round(self.clock.phase, 1), **more}][-100:]
    cloudlog.event("spas steering", what=what, stat=self.stat, speed=CS.vEgo, **more)
    self.publish()

  def publish(self) -> None:
    swings = self.wobble.speeds if self.wobble else {}
    speeds = {k: {**s, **swings.get(k, {})} for k, s in self.speeds.items()}
    self.save({"againWorks": self.again_works, "motorRate": None if self.motor is None else round(self.motor), "quickFailed": self.quick_failed,
               "wobble": self.wobble.result() if self.wobble else None, "zeroWaits": self.zeros.result() if self.zeros else None,
               "state": self.state, "stat": self.stat, "refused": self.refused, "counts": self.counts, "speeds": speeds, "events": self.events,
               "angleSteering": self.status, "againIn": self.again_in_seconds, "offWhy": self.off_why, "drops": self.drops, "faults": self.faults,
               "speedOne": self.one.result(), "inARow": self.in_a_row, "why": self.why, "without": {why: round(s, 1) for why, s in self.without.items()},
               "maxMph": 0.0 if self.off_why else round(min(self.take_below, WALKING if self.again_in else math.inf) * CV.MS_TO_MPH, 1)})

  def by_speed(self, CS) -> None:
    low = int(max(CS.vEgo, 0.0) * CV.MS_TO_MPH // 5 * 5)
    s = self.speeds.setdefault(f"{low}-{low + 5}", {"seconds": 0.0, "maxBehind": 0.0, "maxAngle": 0.0, "maxHand": 0.0})
    s["seconds"] = round(s["seconds"] + DT_CTRL, 2)
    for name, value in (("maxBehind", self.command - CS.steeringAngleDeg), ("maxAngle", CS.steeringAngleDeg), ("maxHand", CS.steeringTorque)):
      s[name] = max(s[name], round(abs(float(value)), 1))

  def see_wobble(self, CS) -> None:
    """Every step. Only measures: an error in here must not end angle steering"""
    if self.wobble is None:
      return
    try:
      if self.state != "steer":
        if self.wobble.step:
          self.wobble.reset()
      elif found := self.wobble.update(CS.vEgo * CV.MS_TO_MPH, CS.steeringAngleDeg, self.command, self.sensor):
        self.note("wobble", CS, wobble=found)
    except Exception:
      cloudlog.exception("spas wobble failed")
      self.wobble = None

  # *** the handshake, steering, and the cancel ***

  def go(self, state: str) -> None:
    self.state, self.since, self.step, self.left, self.behind = state, 0, 0, 0, 0
    if state == "ask":
      self.blocked = self.asked = 0
      self.answers = AGAIN if self.stat == 7 else FAILED if self.stat in (6, 8) else FIRST

  def said_no(self, what: str, CS) -> None:
    if self.state == "ask" and self.answers is AGAIN:
      self.again_works = False
    if self.state == "steer" and self.quick and self.since_quick < AFTER_QUICK:
      self.quick = False
      self.quick_failed += 1
    self.note(what, CS, **(self.about_trial if self.trial else {}))
    self.returning, self.judges_trial = True, (self.zeros_heard * DT_CTRL, self.gaps_seen) if self.trial else None
    if what in ("epsLeft", "epsFault"):  # perhaps a hand or a fault comes with it
      self.judge, self.judged = JUDGE, (what == "epsFault", False)
    else:
      self.count(what, CS)
    self.go("cancel")

  def see_end(self, CS) -> None:
    """Every step: a fault that stays, and what it was when the power steering has just let go"""
    fault = self.has_fault(CS)
    self.fault = self.fault + 1 if (fault or self.silence >= SILENT) and CS.vEgo > MOVES else 0
    if self.fault > FAULT_STAYS:
      self.judge = 0
      self.give_up("fault", CS)
    if not self.judge:
      return
    self.judge -= 1
    with_fault, hand = self.judged
    self.judged = with_fault or fault, hand or CS.steeringPressed
    if self.judge:
      return
    with_fault, hand = self.judged
    if self.judges_trial is not None and (with_fault or not hand):
      self.one.add("faults" if with_fault else "left", *self.judges_trial)
    if with_fault:
      self.faults += 1
      self.only_slow |= self.checked
      if self.faults >= MAX_FAULTS:
        self.give_up("fault", CS)
      else:
        self.wait = self.again_in = round(FAULT_WAIT / DT_CTRL) - JUDGE
        self.note("triesAgain", CS, inSeconds=FAULT_WAIT, fault=True)
    elif hand:
      self.wait, self.resume, self.returning = 0, True, False
      self.note("byHand", CS)
    else:
      self.count("epsLeft", CS, JUDGE)

  def has_fault(self, CS) -> bool:
    return bool(self.lamp > 0 or CS.steerFaultTemporary or CS.steerFaultPermanent)

  def count(self, what: str, CS, ago: int = 0) -> None:
    """It has let go or said no, so many steps ago: when it is asked again, if at all. panda's refusals count for themselves"""
    self.good = 0
    if what == "pandaRefused":
      self.refused, self.wait = self.refused + 1, WAIT_AFTER_REFUSED
      if self.refused >= MAX_REFUSED:
        self.give_up("refused", CS)
      return
    said_no = what.startswith("refused")
    self.drops, self.in_a_row, self.no_in_a_row = self.drops + 1, self.in_a_row + 1, self.no_in_a_row + 1 if said_no else 0
    if self.no_in_a_row >= MAX_NO or self.in_a_row >= MAX_IN_A_ROW or (self.drops >= MAX_WITHOUT_RETURNS and not self.returns):
      self.give_up("refused" if self.no_in_a_row >= MAX_NO else "dropouts", CS)
      return
    seconds = max(AGAIN_AFTER[min(self.in_a_row, len(AGAIN_AFTER)) - 1], AFTER_NO if said_no else 0)
    self.again_in = max(1, round(seconds / DT_CTRL) - ago)
    self.wait = min(self.again_in, WAIT_AFTER_REFUSED)
    self.note("triesAgain", CS, inSeconds=seconds)

  def give_up(self, why: str, CS) -> None:
    """For the rest of the drive"""
    if not self.off_why:
      self.off_why, self.again_in, self.returning = why, 0, False
      self.note("offForThisDrive", CS, why=why)

  def see_good(self, CS) -> None:
    """Every step: what it makes up for by steering well"""
    self.again_in = max(0, self.again_in - 1)
    self.steers_for = self.steers_for + 1 if self.state == "steer" else 0
    if self.steers_for >= WORKS:
      self.again_in = self.in_a_row = self.no_in_a_row = 0
    if self.state == "steer" and CS.vEgo > MOVES:
      self.good += 1
      if self.good >= MAKES_UP:
        self.good, self.refused = 0, max(0, self.refused - 1)

  @property
  def careful(self) -> bool:
    return self.in_a_row >= CAREFUL

  def calm_ahead(self, CS) -> bool:
    """Whether the model's path is straight for long enough that a start may fail"""
    return self.calm_for(CALM_AHEAD if self.careful else CALM_SOON, STRAIGHT, CS)

  def calm_for(self, seconds: float, accel: float, CS) -> bool:
    path = [angle for t, angle in self.ahead if t <= seconds] if self.ahead_age <= MODEL_KEPT else []
    return len(path) > 0 and all(abs(self.VM.calc_curvature(math.radians(angle), CS.vEgo, 0.0)) * CS.vEgo ** 2 < accel for angle in path)

  def ask_driver(self, params) -> None:
    """For card's params thread: what the driver has tapped, and whether there is anything to ask"""
    self.said_yes = params.get_bool(SPEED_TODAY)
    asks = self.one.runs and self.trials < TRIALS and not self.off_why and not self.broken
    if asks != self.asks:
      self.asks = asks
      params.put_bool(SPEED_ASKS, asks, block=True)

  def see_trial(self, CS) -> None:
    """Every step: whether the next time by angle is a trial with 1 km/h"""
    self.trial_wait = max(0, self.trial_wait - 1)
    if self.state == "off":
      self.trial = self.said_yes and self.one.runs and self.trials < TRIALS and \
                   not self.trial_wait and not self.only_slow and self.clock_clear and TRIAL_FROM < self.shown(CS) < TRIAL_BELOW and \
                   self.calm_for(AHEAD, STRAIGHT, CS) and not self.no_gaps(CS)

  def no_gaps(self, CS) -> bool:
    """This trial needs them, and panda wouldn't leave any out"""
    return self.one.every > 0 and (abs(CS.steeringAngleDeg) > GAP_WHEEL or CS.vEgoRaw < GAP_SLOWEST)

  @property
  def about_trial(self) -> dict:
    return {"trial": round(self.zeros_heard * DT_CTRL, 2), "step": self.one.begun, "every": self.one.every, "gaps": self.trial_gaps}

  @property
  def gaps_seen(self) -> bool:
    return self.one.every == 0 or self.trial_gaps >= GAPS_SEEN * self.since / self.one.every

  @property
  def clock_clear(self) -> bool:
    """The power steering reads panda's answers for sure, and never the real speed"""
    return self.clock is not None and self.clock.phase is not None and not TRIAL_CLOCK[0] < self.clock.phase < TRIAL_CLOCK[1]

  def trial_over(self, CS) -> bool:
    """Also long before a bend: torque has to hold that one"""
    return self.zeros_heard >= TRIAL_ZEROS or self.shown(CS) < TRIAL_SLOWEST or not self.clock_clear or self.wheel_accel > EASY or \
           not self.calm_for(AHEAD, EASY, CS) or self.no_gaps(CS)

  @property
  def take_below(self) -> float:
    return min(TAKE_BELOW, HOLDS_BELOW, SLOW_BELOW if self.only_slow else math.inf)

  @property
  def give_above(self) -> float:
    return min(GIVE_ABOVE, HOLDS_UNTIL)

  @property
  def status(self) -> str:
    """One of whiskersCarState.angleSteering, for angle_off.py and the driving screen"""
    if self.broken:
      return "offError"
    if self.off_why:
      return {"fault": "offFault", "dropouts": "offDropouts", "refused": "offRefused"}[self.off_why]
    return "waits" if self.returning else "ready"

  @property
  def again_in_seconds(self) -> int:
    return math.ceil(self.again_in * DT_CTRL) if self.status == "waits" else 0

  def see_why(self, CS, CC, paused: bool, hand: bool) -> None:
    """Every step, for the driving screen and WhiskersSpasResult: what keeps it from steering by angle now. Nothing while openpilot doesn't steer anyway"""
    if self.state == "steer" or self.off_why or not (CC.enabled and CC.latActive) or paused or CS.brakePressed:
      self.why = "none"
      return
    if CS.steeringPressed or hand:
      self.why = "hand"
    elif self.checked and CS.vEgo <= HOLDS_BELOW:
      self.why = "none"              # only some bends are by angle here
    elif CS.vEgo > self.take_below or (self.wait and not self.returning):  # the wait after it was handed over
      self.why = "speed"
    elif self.again_in or self.state != "off" or self.told_zero or (self.about_to_let_go and CS.vEgo > WALKING):
      self.why = "retries" if self.returning or self.about_to_let_go else "none"
    else:
      self.why = "bend"
    self.without[self.why] = self.without.get(self.why, 0.0) + DT_CTRL

  def see_motor(self, CS) -> None:
    """Every step: how fast the wheel turns while it is well behind the angle asked for. That decides how early it has to come back"""
    self.turned.append(CS.steeringAngleDeg)
    behind = self.command - CS.steeringAngleDeg
    speed = (self.turned[-1] - self.turned[0]) / (RATE_OVER * DT_CTRL) if len(self.turned) > RATE_OVER else 0.0
    if self.state == "steer" and self.motor is not None and abs(speed) > self.motor:
      self.motor = abs(speed)        # it does at least that. Else a hand that once held the wheel back would count for good, as it keeps up with RATE
    if self.state != "steer" or abs(behind) < PULLS or (self.pulls and behind * self.pulls < 0.0):
      self.fastest, self.pulls = 0.0, 0
      return
    self.pulls += 1 if behind > 0.0 else -1
    self.fastest = max(self.fastest, speed * math.copysign(1.0, behind))
    if abs(self.pulls) >= PULLS_FOR:
      self.motor = max(self.fastest, SLOWEST)

  def rate(self, CS) -> float:
    """Degrees per second that are asked for at most, by speed"""
    rate = between(CS.vEgoRaw, QUICK_UNTIL, USUAL_FROM, QUICK_RATE, RATE) if self.quick else RATE
    # an angle that runs away from a slower motor only has to come back first
    return min(rate, max(RATE, MORE * self.motor)) if self.motor else rate

  def let_torque_begin(self, CS) -> None:
    """The power steering has let go in a turn: as much torque as held the wheel, but for a margin. See panda's hyundai_torque_begins"""
    held = max(min(self.wheel), 0.0) + min(max(self.wheel), 0.0)  # the least of the last 0.1 s
    accel = self.VM_limits.calc_curvature(math.radians(held), CS.vEgoRaw, 0.0) * CS.vEgoRaw ** 2
    self.begin_with = int(max(-BEGIN_MAX, min(BEGIN_MAX, accel * BEGIN_TORQUE))) if self.begins else 0
    self.begin_age = self.left - 1

  def see_begin(self, CS, CC) -> None:
    """Every step: whether torque begins now. Once, not in a fault of the power steering, and never after the driver has done something"""
    if not self.begin_with:
      return
    if self.state not in ("cancel", "off") or self.stat == 5 or CS.steeringPressed or CS.brakePressed or not CC.enabled or self.not_paused == 0 or \
       self.begin_age > BEGIN_UNTIL:
      self.begin_with = 0
    elif self.begin_age >= BEGIN_WAIT and CC.latActive and not CS.steerFaultTemporary:
      self.torque_begins, self.begin_with = self.begin_with, 0
    self.begin_age += 1

  def tell_torque(self, controller) -> None:
    """controller: the car's CarController, before it makes this step's messages"""
    if self.torque_refused:
      controller.apply_torque_last = 0  # panda counts from there, and would refuse everything above it
    controller.torque_begins = self.torque_begins

  @staticmethod
  def may_be_behind(CS, VM) -> float:
    v = max(CS.vEgoRaw, 1.0)
    return max(MIN_BEHIND, min(MAX_BEHIND, math.degrees(VM.get_steer_from_curvature(BEHIND_ACCEL / v ** 2, v, 0.0))))

  def machine(self, want: bool, target: float, CS) -> list[CanData]:
    """Every 10 ms. target: degrees at the wheel"""
    self.since += 1
    if self.state == "off" and want:
      self.go("ask")
      self.used = True
      self.trials, self.trial_wait = self.trials + self.trial, BETWEEN_TRIALS if self.trial else self.trial_wait
      self.note("ask", CS)
    elif self.state in ("ask", "steer") and not want:
      by_itself = self.state == "steer" and self.stat == 7 and not (CS.steeringPressed or CS.brakePressed)
      if by_itself:
        self.left = 1
        self.let_torque_begin(CS)    # it has let go by itself, and its lamp or a fault came in the same step, as on 2027-01-01
      if CS.vEgo > MOVES and (self.has_fault(CS) or by_itself):
        self.said_no("epsFault" if self.has_fault(CS) else "epsLeft", CS)
      else:
        self.note("cancel", CS)
        self.go("cancel")
    elif self.state in ("ask", "steer") and self.blocked >= MAX_BLOCKED:
      self.said_no("pandaRefused", CS)

    may_be_behind = self.may_be_behind(CS, self.VM_limits)
    if self.state == "ask":
      self.command = CS.steeringAngleDeg
      self.asked += 1
      if self.stat in self.answers[self.step][1] and self.since >= STEP_MIN:
        self.since, self.step = 0, self.step + 1
        if self.step == len(self.answers):
          self.again_works |= self.answers is AGAIN
          self.soft, self.gap = 0, None
          self.resume = self.returning = False
          self.go("steer")
          self.trial_gaps = 0
          self.note("steers", CS)
      elif self.asked > ASK_MAX:
        self.said_no(f"refusedAfter{self.answers[self.step][0]}", CS)
    elif self.state == "steer":
      self.left = 0 if self.stat == 5 else self.left + 1
      behind = self.command - CS.steeringAngleDeg
      comes_along = len(self.wheel) > COMES_FOR and (self.wheel[-1] - self.wheel[0]) * math.copysign(1.0, behind) > COMES_ALONG * COMES_FOR * DT_CTRL
      self.behind = self.behind + 1 if abs(behind) > may_be_behind and not comes_along else 0
      if self.left > LEFT or self.stat == 7:
        self.let_torque_begin(CS)
        self.said_no("epsLeft", CS)
      elif self.behind > BEHIND:
        self.said_no("notFollowing", CS)
    elif self.state == "cancel" and self.since > CANCEL_MIN and (self.stat == 7 or self.since > CANCEL_MAX):
      self.go("off")

    if self.state == "off" or (self.frame % 2 and not (self.state == "cancel" and self.since == 0)):
      return []
    self.alive += 1
    if self.state == "cancel":
      return [spas11(7, CS.steeringAngleDeg, self.alive)]
    if self.state == "ask":
      return [spas11(self.answers[self.step][0], self.command, self.alive)]
    self.command = self.next_command(target, may_be_behind, CS)
    return [spas11(5, self.command, self.alive)]

  def next_command(self, target: float, may_be_behind: float, CS) -> float:
    """degrees at the wheel, for the next message in state 5"""
    if self.soft < SOFT_FOR and self.wheel_accel < RESUME_ACCEL:
      # only what the hand or torque left between the wheel and the path goes away softly. The path itself is followed as always: with all of it slowed down,
      # the wheel
      # was still at 88 degrees on the way out of a turn where the path wanted 11
      self.gap = self.command - target if self.gap is None else self.gap
      grows = WALKING_GROWS if CS.vEgo < WALKING else SOFT_GROWS
      most = min(SOFT_RATE + grows * self.soft * DT_CTRL, self.rate(CS)) * 2 * DT_CTRL
      self.gap -= max(-most, min(most, self.gap))
      target += self.gap
    else:
      self.gap = None
    last, step = self.command, self.rate(CS) / 50
    self.since_quick += 2
    limits = SimpleNamespace(ANGLE_LIMITS=AngleSteeringLimitsVM(MAX_ANGLE, MAX_ANGLE_RATE=step), STEER_STEP=2)
    self.command = apply_steer_angle_limits_vm(target, last, CS.vEgoRaw, CS.steeringAngleDeg, True, limits, self.VM_limits)
    # its limit for sideways acceleration may sink faster than the wheel may turn: panda would refuse such a step
    self.command = max(last - step, min(last + step, self.command))
    if abs(self.command - last) > RATE / 50 + 0.05:
      self.since_quick = 0
    ahead = may_be_behind + MAX_AHEAD
    return max(CS.steeringAngleDeg - ahead, min(CS.steeringAngleDeg + ahead, self.command))

  @property
  def wanted(self) -> bool:
    if self.trial:
      return True
    if self.checked and not self.always:
      return self.need if self.state in ("ask", "steer") else self.short_bend >= SURE and not self.only_slow
    return self.always or self.need or not self.only_tight

  @property
  def about_to_let_go(self) -> bool:
    """The power steering would read the true speed soon"""
    return self.clock is not None and self.clock.bad

  @property
  def heard_enough(self) -> bool:
    return self.zeros_heard >= MOST_ZEROS

  def shown(self, CS) -> float:
    """What the power steering compares with the false 0. While the car brakes the dash shows more than the wheels"""
    return CS.vEgo if self.dash is None else max(CS.vEgo, self.dash)

  def see_five_seconds(self, CS) -> None:
    """Every step: how much of the 5 s is used up that the power steering waits before its fault"""
    self.checked = self.shown(CS) > CHECKED_FROM
    if self.since_any_zero > HEARS_TRUTH:
      self.zeros_heard = 0
    elif self.checked:
      self.zeros_heard += 1

  @property
  def owns(self) -> bool:
    """Whether the usual torque has to stay away. panda refuses both together, and for the time of one message after the last state 5.
    Nor before torque may begin above 0: panda allows that for the first message only"""
    return self.state in ("ask", "steer") or self.begin_with != 0 or \
           (self.state == "cancel" and self.since < (3 if self.stat == 5 else 0 if self.torque_begins else 1))

  @property
  def by_angle(self) -> bool:
    """It steers, or is about to: for too_tight.py"""
    return not self.broken and (self.state in ("ask", "steer") or self.coming)

  @property
  def cannot_follow(self) -> bool:
    """It steers, but the wheel isn't where the path wants it, in or out of a tight corner: for too_tight.py"""
    return self.state == "steer" and (self.off_path > OFF_PATH_FOR or self.ends_in_bend)

  @property
  def ends_in_bend(self) -> bool:
    """It has to let go within a second, and torque would begin from nothing"""
    return self.state == "steer" and self.zeros_heard >= MOST_ZEROS - SAY_BEFORE and self.wheel_accel > EASY

  @property
  def take_over(self) -> bool:
    """Neither angle nor torque: card makes a steering fault of it, openpilot disengages"""
    return self.tell > 0

  @property
  def dropped(self) -> bool:
    """Angle steering has just ended by itself while rolling, and not on a straight road. Torque takes over from nothing: the driver is told"""
    return self.warn > 0

  def lost_control(self, CS) -> list[CanData]:
    """openpilot's controls don't answer any more: let go"""
    self.frame += 1
    self.begin_with = 0
    return self.machine(False, 0.0, CS)

  def path(self, CS, curvature: float, vp) -> float:
    self.VM.update_params(max(vp.stiffnessFactor, 0.1), max(vp.steerRatio, 0.1))
    return math.degrees(self.VM.get_steer_from_curvature(-curvature, CS.vEgo, vp.roll)) + vp.angleOffsetDeg

  def on_time(self, angle: float, CS, delay: float | None) -> float:
    """angle: what openpilot asks for now, for in delay seconds. Returns the one that is due now. Where the motor couldn't get from there to
    the later ones in time, it goes half of the missing way ahead: that keeps the largest error smallest. Always between the angles of the wait"""
    self.due.append(angle)
    if not self.waits:
      return angle
    wait = max(0.0, min(MOST_WAIT, (USUAL_DELAY if delay is None or not math.isfinite(delay) else delay) - ANSWERS))
    path = [abs(a) for _, a in self.ahead] if self.ahead_age <= MODEL_KEPT else []
    wait *= between(CS.vEgo, WAITS_FROM, WAITS_ALL, 0.0, 1.0) * between(max(abs(angle), abs(CS.steeringAngleDeg), *path), GENTLE, TIGHT, 1.0, 0.0)
    asked = list(self.due)[-1 - round(wait / DT_CTRL):]
    step = BACK_SHARE * min(self.rate(CS), self.motor or SHOWN_RATE) * DT_CTRL
    least, most = max(a - step * i for i, a in enumerate(asked)), min(a + step * i for i, a in enumerate(asked))
    return (least + most) / 2        # asked[0] is in both, so without a hurry it is that one

  def back_in_time(self, target: float, rate: float) -> float:
    """target, or less, so that the wheel can be back in the middle when the model's path is: only what the path itself takes back counts, as the model shows
    bends too wide. Never more than target, and never to the other side"""
    if not self.ahead or self.ahead_age > MODEL_KEPT:
      return target
    side = math.copysign(1.0, target)
    now = side * self.ahead[0][1]
    early = max(now - side * angle - BACK_SHARE * rate * t for t, angle in self.ahead) if now > 0.0 else 0.0
    share = between(self.motor or SHOWN_RATE, SLOW_MOTOR, QUICK_MOTOR, SLOW_EARLY, EARLY)
    return side * max(0.0, abs(target) - share * max(0.0, early))

  def hold(self, CS, target: float, curvature: float, vp, stop: float | None) -> float:
    """target, or in the last meters of a stop the angle that the wheel was asked for when they began. stop: m, None if there is none or a turn is known"""
    if stop is None or self.state != "steer" or self.let_go:
      if self.held is not None:
        self.soft, self.gap = 0, None  # back to the path softly
      self.held = None
      self.let_go = self.let_go and stop is not None
      return target
    if self.held is None:
      self.held = self.command
      self.soft, self.gap = SOFT_FOR, None  # what is left of a soft start would turn the held wheel farther out, by 40 degrees on 0000004c
      self.note("holds", CS, stop=round(stop, 1))
    held = -self.VM.calc_curvature(math.radians(self.held - vp.angleOffsetDeg), CS.vEgo, vp.roll)
    if abs(curvature - held) * stop ** 2 / 2 > HELD_OFF:  # a bend right up to the line
      self.let_go = True
      return self.hold(CS, target, curvature, vp, stop)
    return self.held

  def see_path(self, model) -> None:
    """The angles of the model's path from NOW to AHEAD"""
    t, v = list(model.orientationRate.t), list(model.velocity.x)
    points = [(at, math.degrees(self.VM.get_steer_from_curvature(-rate / speed, speed, 0.0)))
              for at, rate, speed in zip(t, model.orientationRate.z, v, strict=False) if at < AHEAD and speed > 1.0]
    before, after = [p for p in points if p[0] <= NOW], [p for p in points if p[0] > NOW]
    self.ahead = []
    if before and after and all(math.isfinite(angle) for _, angle in points):
      (t0, a0), (t1, a1) = before[-1], after[0]
      self.ahead = [(0.0, a0 + (a1 - a0) * (NOW - t0) / (t1 - t0)), *((at - NOW, angle) for at, angle in after)]
    self.ahead_age = 0

  def see_short_bend(self, model) -> None:
    """One that torque can't hold, begins in a moment and is over before the power steering's 5 s are"""
    begins = ends = None
    most = 0.0
    for t, rate, v in zip(model.orientationRate.t, model.orientationRate.z, model.velocity.x, strict=False):
      accel = abs(rate * v)
      if not math.isfinite(accel):
        begins = None
        break
      begins = t if begins is None and accel > STRAIGHT else begins
      most = max(most, accel)
      if begins is not None and accel > EASY:
        ends = None
      elif begins is not None and most > EASY:
        ends = t if ends is None else ends
      if t > SHORT_ENDS:
        break
    short = begins is not None and begins < SHORT_BEGINS and ends is not None and ends < SHORT_ENDS and most > SHORT_LOAD * self.capacity
    self.short_bend = self.short_bend + 1 if short else 0

  def look_ahead(self, model) -> None:
    """Every 10 ms. model: modelV2 when there is a new one. Sets need: whether a turn is coming that torque doesn't hold well, or is still under way"""
    self.quiet += 1
    self.ahead_age += 1
    if model is not None:
      self.see_path(model)
      self.see_short_bend(model)
      self.load = path_load(model, self.VM, self.capacity)
      self.tight = self.tight + 1 if self.load > START_LOAD else 0
      if self.load > STOP_LOAD:
        self.quiet = 0
      if self.tight >= SURE:
        self.need = True
    if self.quiet > QUIET:
      self.need, self.tight = False, 0

  def see_hand(self, CS) -> None:
    """For every new carState, before anybody reads it: what the torque sensor says without the wheel's own swing. Else it is a hand, and with the turn signal
    a nudge to either side. The limits of the usual torque need the sensor itself, as panda has it: see give_back()"""
    self.sensor = CS.steeringTorque
    self.torques.append(self.sensor)
    self.rings = RINGS_FOR if self.state in ("ask", "steer") else max(0, self.rings - 1)
    by_angle = self.state in ("ask", "steer")
    now = (CS.steeringAngleDeg, self.command if by_angle else CS.steeringAngleDeg)
    self.turning.append(now)
    fast = max(abs(a - b) for a, b in zip(now, self.turning[0], strict=True)) > TURNS_FAST * SWING * DT_CTRL
    self.calm = 0 if fast else self.calm + 1
    self.hand_has_it &= self.rings > 0
    if self.rings:
      CS.steeringTorque = sum(self.torques) / len(self.torques)
      # once the power steering has let go by itself the wheel springs back: that is no light hand
      CS.steeringPressed = abs(CS.steeringTorque) > HAND or ((by_angle or self.hand_has_it) and self.light_touch)
      self.hand_has_it |= by_angle and CS.steeringPressed

  @property
  def light_touch(self) -> bool:
    """A push to one side that is lighter than what counts as a hand for torque, and isn't the wheel's own weight"""
    if not self.light or self.calm <= TURNED_FAST or len(self.torques) < SWING:
      return False
    mean = sum(self.torques) / SWING
    return abs(mean) > LIGHT_HAND and min(torque * math.copysign(1.0, mean) for torque in self.torques) > -OTHER_SIDE

  def give_back(self, CS) -> None:
    CS.steeringTorque = self.sensor

  def update(self, CS, CC, vp, can, torque_taken: bool, paused: bool = False, model=None, stop: float | None = None,
             delay: float | None = None) -> list[CanData]:
    """See steer(). After any error in it: let go, and torque steers for the rest of the drive"""
    if not self.broken:
      try:
        return self.steer(CS, CC, vp, can, torque_taken, paused, model, stop, delay)
      except Exception:
        cloudlog.exception("spas steering failed")
        self.warn = WARN if self.state == "steer" and not CS.steeringPressed and not CS.brakePressed and CS.vEgo > WARN_ABOVE else 0
        self.tell = 0
        self.state, self.since = "cancel" if self.used else "off", 0
    self.torque_begins, self.begin_with, self.torque_refused = 0, 0, False
    self.broken += 1
    self.warn = max(0, self.warn - 1)
    self.since += 1
    self.alive += 1
    if self.since > CANCEL_MAX:
      self.state = "off"
    return [spas11(7, CS.steeringAngleDeg, self.alive)] if self.state == "cancel" and self.broken % 2 else []

  def steer(self, CS, CC, vp, can, torque_taken: bool, paused: bool, model, stop: float | None = None,
            delay: float | None = None) -> list[CanData]:
    """Every 10 ms. CS: carState, CC: carControl, vp: vehicleParameters or None if it isn't valid, can: (address, data, bus) of this step,
    torque_taken: CF_Mdps_ToiActive, paused: only the steering is on, after braking. panda takes no angle then. model: modelV2 when there is a new one.
    stop: m to where the car will stand, None if that is far or a turn is known, see last_meters.py.
    delay: lateralDelay, s ahead for which the curvature is asked for. Returns what to send"""
    self.frame += 1
    self.read(can)
    self.wait = max(0, self.wait - 1)
    self.not_paused = 0 if paused else self.not_paused + 1
    self.tell = max(0, self.tell - 1)
    self.warn = max(0, self.warn - 1)
    self.no_torque = self.no_torque + 1 if self.used and CC.latActive and not self.owns and not torque_taken else 0
    if self.no_torque > NO_TORQUE:
      self.note("noTorque", CS)
      self.no_torque, self.tell = 0, TELL

    self.always = self.shown(CS) < (min(ALWAYS_UNTIL, SLOW_UNTIL) if self.always else min(ALWAYS_BELOW, SLOW_BELOW))
    self.see_five_seconds(CS)
    self.look_ahead(model)
    self.see_trial(CS)
    if vp is not None:
      self.parameters, self.parameters_age = vp, 0
    elif self.state == "steer" and self.parameters_age < PARAMETERS_KEPT:
      vp, self.parameters_age = self.parameters, self.parameters_age + 1
    self.wheel.append(CS.steeringAngleDeg)
    self.see_motor(CS)
    self.hands_off = 0 if CS.steeringPressed else self.hands_off + 1
    self.free = 0 if CS.steeringPressed or abs(CS.steeringTorque) > LIGHT_HAND else self.free + 1
    self.soft = min(self.soft + 1, SOFT_FOR)
    if self.state in ("ask", "steer") and CS.steeringPressed:
      self.resume = True
    self.see_end(CS)
    self.see_good(CS)
    if CS.brakePressed or paused or not CC.enabled or not self.wanted or self.free > RESUME_FOR:
      self.resume = False
    if vp is not None:
      self.wheel_accel = abs(self.VM.calc_curvature(math.radians(CS.steeringAngleDeg - vp.angleOffsetDeg), CS.vEgo, 0.0)) * CS.vEgo ** 2
    no_hand = not CS.steeringPressed if self.state in ("ask", "steer") else self.hands_off >= HANDS_OFF or (self.resume and self.free >= FREE)
    slow = self.state == "steer" and CS.vEgo < HOLD_BELOW  # it holds the wheel while the car stands, where openpilot's steering is off
    healthy = CS.canValid and vp is not None and self.silence < SILENT and not (self.lamp or CS.steerFaultTemporary or CS.steerFaultPermanent)
    may_steer = (CC.latActive or slow) and CC.enabled and self.not_paused >= AFTER_PAUSE
    want = may_steer and healthy and no_hand and not CS.brakePressed and not self.off_why
    target = wanted_angle = self.command
    if slow:
      self.gap = self.held = None    # the wheel is held where it is, and the path counts again from there
    if slow or vp is None:
      self.due.clear()
    if vp is not None and not slow:
      wanted_angle = self.on_time(self.path(CS, CC.actuators.curvature, vp), CS, delay)
      soon = max(CS.vEgoRaw + SOON * max(0.0, min(MAX_ACCEL, CS.aEgo)), 1.0)
      most = max(FAST_ANGLE, min(most_angle(soon), get_max_angle_vm(soon, self.VM_limits, LIMITS)))
      target = max(-most, min(most, self.back_in_time(wanted_angle, min(self.rate(CS), self.motor or SHOWN_RATE))))
      target = self.hold(CS, target, CC.actuators.curvature, vp, stop)
    is_straight = abs(CS.steeringAngleDeg - target) < min(5.0, self.may_be_behind(CS, self.VM_limits)) and \
                  abs(CC.actuators.curvature) * CS.vEgo ** 2 < STRAIGHT
    self.straight = self.straight + 1 if is_straight else 0
    # on the way out of a turn the path runs away from the wheel, and holding the wheel there would keep the car turning: torque straightens it first
    too_far = (CS.steeringAngleDeg - target) * math.copysign(1.0, CS.steeringAngleDeg) > RESUME_OVER
    in_bend = self.resume and CS.vEgo < BEND_BELOW and self.again_works and self.wheel_accel < RESUME_ACCEL and not too_far and self.load > TORQUE_HOLDS
    centered = vp is not None and abs(CS.steeringAngleDeg - vp.angleOffsetDeg) < CENTERED
    too_fast = CS.vEgo > GIVE_ALWAYS
    used_up = self.heard_enough or (self.zeros_heard > SOON_OVER and self.wheel_accel < EASY and abs(CC.actuators.curvature) * CS.vEgo ** 2 < EASY)
    if self.trial and self.state in ("ask", "steer") and want and self.trial_over(CS):
      held = self.state == "steer" and self.zeros_heard >= TRIAL_ZEROS
      if held and self.gaps_seen:
        self.one.add("held", self.zeros_heard * DT_CTRL)
      self.note("trialEnds" if not held else "oneHeld" if self.gaps_seen else "noGaps", CS, **self.about_trial)
      self.go("cancel")
      want = False
    elif self.state in ("ask", "steer") and want and self.checked and not self.trial and used_up:
      self.note("timeUp", CS)
      self.go("cancel")              # before its fault: that would cost the lamp, and torque for a moment
      want = False
    elif self.state in ("ask", "steer") and want and (too_fast or (CS.vEgo > self.give_above and self.straight >= STRAIGHT_FOR)):
      self.note("tooFast" if too_fast and not is_straight else "handedOver", CS)
      self.wait = WAIT_AFTER_REFUSED
      self.go("cancel")
      if too_fast and not is_straight:
        self.warn = WARN             # torque begins from nothing in a bend
      want = False
    elif self.state == "steer" and want and not self.wanted and self.straight >= STRAIGHT_FOR and centered and not slow:
      self.note("turnOver", CS)
      self.wait = AFTER_TURN
      self.go("cancel")
      want = False
    waits_for_hand = False
    if self.state == "off":          # nothing steers during the handshake: only where it is straight. The gas pedal doesn't matter (until home24 it did)
      want = want and not slow and not self.wait and self.refused < MAX_REFUSED and abs(CS.steeringAngleDeg) < most_angle(CS.vEgo) and \
             CS.vEgo < self.take_below and self.wanted and not self.judge and (not self.again_in or CS.vEgo < WALKING) and \
             not (self.about_to_let_go and CS.vEgo > WALKING) and (not self.checked or self.told_zero > 0 or self.zeros_heard == 0)
      waits_for_hand = want and self.light_touch  # it would let go at once again
      want = want and not waits_for_hand
      if self.returning and CS.vEgo > WALKING and not in_bend:
        want = want and self.calm_ahead(CS)  # before coming: too_tight.py has to speak before a bend that torque gets
      self.coming = want and (in_bend or self.straight > 0)
      if CS.vEgo > WALKING:
        want = want and (in_bend or self.straight >= (STRAIGHT_AGAIN if self.returning and not self.careful else STRAIGHT_FOR))
      else:                          # driving off into a turn, the path is never straight: the wheel still is, or the car is too slow for it to matter
        want = want and (in_bend or self.straight >= 1 or centered or self.wheel_accel < STRAIGHT)
      self.told_zero = self.told_zero + 1 if want else 0
      want = self.told_zero > FALSE_FIRST
    else:
      self.coming = False
    steered = self.state == "steer"
    sends = self.machine(want, target, CS)
    self.see_begin(CS, CC)
    # with the wheel near the middle and staying there, torque takes over unnoticed. After a stop that is nearly always so, and "Take Control" at every start
    # would be a false alarm
    unnoticed = vp is not None and abs(CC.actuators.curvature) * CS.vEgo ** 2 < STRAIGHT and abs(target) < STRAIGHT_ANGLE and \
                abs(target - CS.steeringAngleDeg) < self.may_be_behind(CS, self.VM_limits)
    if steered and self.state != "steer" and may_steer and not CS.steeringPressed and not CS.brakePressed and CS.vEgo > WARN_ABOVE and not unnoticed:
      self.warn = WARN               # any end but the driver's
    off_path = self.state == "steer" and not slow and self.held is None and CS.vEgo > WARN_ABOVE and self.gap is None and \
               abs(wanted_angle - CS.steeringAngleDeg) > OFF_PATH * self.may_be_behind(CS, self.VM_limits)
    self.off_path = self.off_path + 1 if off_path else 0
    if self.off_path == OFF_PATH_FOR + 1:
      self.note("offPath", CS)
    if self.state != "off":
      self.told_zero = 0
    self.see_why(CS, CC, paused, not no_hand or waits_for_hand)
    if self.real_speed is not None and self.real_speed[5] and (self.told_zero or self.state in ("ask", "steer")) and \
       min(self.since_zero, self.since_begun) > (GAP_MISSING if self.trial and self.one.every and self.state == "steer" else ZERO_MISSING):
      self.since_begun = 0
      sends = [false_speed(self.real_speed, self.trial), *sends]
    self.see_wobble(CS)
    if self.state == "steer":
      self.by_speed(CS)
      if self.frame % round(10 / DT_CTRL) == 0:
        self.publish()
    return sends
