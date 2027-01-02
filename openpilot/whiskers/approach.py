"""One rule for everything the car slows down for: stops, curves and cars ahead, and for not dawdling when there is nothing (WhiskersPilot).

Why: on the operator's first drives (2026-12-28, 86 minutes engaged) the driving model's own plan showed a stop 100 m ahead and more, while the
acceleration it asked for stayed at -0.1 to -0.6 m/s^2 and only came to -2 in the last 40 m. It also rolled through stops, and held 4 to 7 mph under
the set speed for a third of the first drive, on clear road. The brakes and the engine did what they were asked. docs/whiskerspilot/APPROACH.md.

Approach is part of the longitudinal planner. cap() is the most acceleration that stops, curves and the car ahead allow. It never asks for more than
the plan, and never for more braking than HARDEST. floor() and calm() are the only things here that raise anything, and they raise the model's request
alone, before the planner takes the lowest of model, cruise and lead: they can't pass the set speed or overrule the lead planner. floor() speeds up on
clear road and says nothing while cap() has any reason. calm() makes light braking for nothing a lift of the foot, for two seconds. Both need the map.

Each part has its own setting. With all of them off the planner doesn't use this at all.
"""
from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import numpy as np

from opendbc.car.hyundai.values import has_camera_objects
from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers import driving_mode, features
from openpilot.whiskers.bend_speed import WIDER
from openpilot.whiskers.lead_braking import NOTHING, Seen, SourcesBraking
from openpilot.whiskers.map_curves import MOST_LATERAL, Slippery
from openpilot.whiskers.seen_line import SeenLine
from openpilot.whiskers.seen_lights import SeenLights

T = np.array(ModelConstants.T_IDXS)
HARDEST = 2.5            # m/s^2 of braking. More is the planner's and Stronger Emergency Braking's business
JERK_ON, JERK_OFF = 1.5, 2.0  # m/s^3

# braking evenly for what the model plans
PLAN_FROM = 14           # index in the plan, 1.9 s on: nearer points say what the model does now, not what it is coming to
EVEN_START = 0.6         # m/s^2, begin when an even slowdown takes this much...
EVEN_KEEP = 0.3          # ...and go on until it takes less than this
AGREED = 6               # frames in a row that have to say so. The mildest of them counts
WORTH = 2.0              # m/s, smaller slowdowns are left to the model
EVEN_LEAD_SOON = 1.0     # s: behind a car that is no slower than ours by then there is nothing to brake for yet. The model plans to stand behind it some
EVEN_LEAD = ((-0.5, 0.5), (1.0, 0.0))  # time, and our car fell back from 15 mph on, crept for 9 s and stood 14 m behind the queue (0d, S 1390). m/s, share
SURE_AFTER = 4.0         # s, where the map knows the road and has no reason there, and nobody is ahead: only a slowdown planned for this long counts in full
REASON_BEND = 1.2        # m/s^2 sideways by the map's radius: a bend is a reason for the speed that gives this much, and not for less
REASON_NEAR = (-40.0, 30.0)   # m from the slowest place of the plan to something on the map that explains it

# curves
# m/s^2 sideways, by how many seconds ahead the bend is. curve_speed.py steps in at 2.8. The farther ahead, the straighter the model plans a bend: on
# the first drives a plan showed 1.4 to 2.0 five seconds before bends that came to 2.3 to 3.2
LATERAL = np.interp(T, [1.5, 4.0], [1.9, 1.4])
# with a map there is no need to guess: it draws bends tighter than they are (2.5 where 1.6 was driven), the model straighter, and the geometric mean
# of the two was right on average from 2 to 6 s ahead. Where the map has no bend, the model's own counts, without the allowance above
LATERAL_MAP = 1.9
LATERAL_NO_BEND = np.interp(T, [1.5, 4.0], [1.9, 2.1])
# All of these are more in wide bends, see WIDE: 67 to 59 mph for an interchange that was driven with 2.0 and no more (0000001d, 13:39)
BEND_FROM = np.interp(T, [1.5, 3.0], [0.0, 1.0])  # nearer than this the model has it right by itself
MODEL_AT_LEAST = 1.6     # times the model's bend, more is not taken from the map
BEND_REACH = 8.0         # m either side of the map's bend
# the bank of the road is known only where the car is, and jumps by 2 degrees within a second: it counts in full for the next moment and not at all for
# a bend farther ahead, and leaning the wrong way takes little. In full, it braked by 1.3 m/s^2 for a bend that took 2.2 sideways without any braking
BANK_FROM = np.interp(T, [1.0, 3.0], [1.0, 0.0])
BANK_SHARE = (0.92, 1.25)
# So wide bends get more ahead of the car, because ramps and highways are banked. Where the car is, the bank is measured, and this doesn't count
WIDE = ((120.0, 250.0), (0.0, 0.5))  # m of radius, m/s^2 more
# a little too fast is worth a little braking: m/s^2 at most, by the speed as a share of what the bend allows
CURVE_WORTH = ((1.07, 1.15, 1.3), (0.4, 0.8, 1.5))
CURVE_MARGIN = 1.0       # m/s too fast for a bend is no reason to brake in it
CURVE_START = 0.35       # m/s^2
CURVE_HARDEST = np.interp(T, [2.5, 4.5], [1.5, 0.7])  # far away it is only a lift of the foot
CURVE_MIN = 5.0          # m/s, never slower than this for a curve
# The gas eases off on the way to a bend's speed, so that nothing has to be braked away in the bend. Without it the model pulled off with 1 m/s^2 in the
# bend, the rule above braked with as much once it was CURVE_MARGIN too fast, and let go again
GAS_TIME = 1.2           # s in which the rest up to the bend's speed may be gained
GAS_OVER = 0.4           # m/s that may stay over it, less than CURVE_MARGIN
GAS_EASE = 0.25          # m/s^2 of slowing down before the bend that nobody minds, less than CURVE_START
GAS_LAG = 0.4            # s until the car does what it is asked
GAS_JERK = (4.0, 2.0)    # m/s^3 off and on
# Where the model already pulls out of the bend that the car is in, braking for the last 2 mph is a lurch: only the gas waits there
OUT_MODEL = (0.0, 0.3)   # m/s^2 that the model asks for
OUT_WITHIN = 2.5         # s ahead that belong to the bend the car is in
OUT_FASTER = 1.2         # times the bend's speed that it takes to brake there, about 2.7 m/s^2 sideways
CURVE_POINTS = 28        # of the plan, 7.7 s

# a complete stop
# m/s, a plan that comes down to this is a stop. The model plans to roll through many: on the first drives every plan this low, some 20 places, was at a
# red light, a stop sign or the end of a road, and one that stops completely (0.7) came only 8 to 17 m before the line. Corners without a stop are
# taken at 3 and more
STOP_PLANNED = 2.0
STOP_SLOWER = 0.7        # and only if it comes down to this share of the speed, or pulling away slowly would be a stop too
STOP_PLANNED_MAP = 4.5   # m/s, instead of STOP_PLANNED with a stop sign on the map at that place
STOP_WITHIN = 45.0       # m, farther stops can still change
STOP_FRAMES = 6
STOP_ENTRY = 13.0        # m/s
MAP_NEAR = 25.0          # m between the model's stop and the map's
STOP_PLANNED_BARE = 1.0  # m/s, where the map knows the road and has nothing to stop for: a tight bend or a turn looks much like a stop
LIGHT_PLANNED = 3.0      # m/s, the same at a light, where turning on green is slow too. Not at a yield, where rolling on at 7 mph is what it's for
BACKED_WITHIN = 70.0     # m, instead of STOP_WITHIN, and at any speed, for a stop where the map has a line
# a stop sign that the map lacks: the model comes down to 3 to 5 mph at it and drives on, and STOP_PLANNED_BARE let it (twice on 2026-12-29). What tells it
# from a turn or a bend is that its plan goes straight on past that place. On 107 recorded minutes only a van in the way looked the same for this long
STRAIGHT = math.radians(10.0)  # that the plan turns...
STRAIGHT_PAST = 6.0      # m, ...up to this far behind its slowest place
STRAIGHT_FRAMES = 16     # in a row...
STRAIGHT_ON = 0.5        # m/s faster again after the slowest place, still within the plan. On the way to a red light the plan ends before the car stands
STRAIGHT_SOON = 15.0     # m, ...and only STOP_FRAMES closer than this: the car has nearly stopped there anyway, and waiting made it hard
# a stronger sign of a line, and earlier: the plan's slowest place stays where it is on the road while the car comes up to it, and the plan is straight there.
# In two hours of recordings that was at 12 stop signs, 2 of them on no map, and one other place. In a corner the plan bends right there, and in traffic the
# place moves along with the car ahead. It holds behind a car too, once that one is past it, and where the road bends on the way (0000000e, 16:13)
FIXED_PLANNED = 2.9      # m/s
FIXED_WITHIN = 60.0      # m
FIXED_ENTRY = 14.0       # m/s
FIXED_FRAMES = 12        # at least,
FIXED_DRIVEN = 10.0, 25.0  # m that the car came closer meanwhile, at least and at most
FIXED_SPREAD = 1.8       # m, standard deviation...
FIXED_DRIFT = 4.0        # ...and from the first to the last of them
FIXED_AWAY = 1.0         # m/s that it moves away: that is traffic
FIXED_BEND = math.radians(10.0)  # that the plan turns within...
FIXED_AROUND = 6.0       # m before and after it
# m that the map's sign lies beyond such a place: then the map is off, and the place counts. With a sign 8 m too far (0e 16:13) the car stood 6 m past the line
FIXED_MAP_OFF = 4.0, 15.0
FIXED_MISSES = 4         # frames without
BENT_FRAMES = 6          # in a row that the plan bends after all: it was no sign...
BENT_AT_LEAST = 8.0      # m, ...unless the car is this close. Many turn right after the line
STRAIGHT_TURN = 30.0     # m, no maneuver of the route nearer than this to that place
# where the map draws a bend this tight and has nothing to stop for, slowing down is for the bend, however straight the plan looks for a while: a junction where
# the road bends (00000007, 27:03) became a stop, and a corner (0000000e, 2:20) at walking pace. At the two signs that no map has there was none, or one of 72 m
BARE_BEND = 40.0         # m of radius
BARE_BEND_SOON = 15.0    # m, it begins at most this far behind the place
BARE_BEND_EASY = 0.5     # m/s^2 on the way to it
BARE_BEND_PLANNED = 0.5  # m/s, instead of STOP_PLANNED_BARE there when the car is slower than GIVE_UP_SPEED: rolling through a corner isn't stopping
# Behind a car that drives on, the slowest place of the plan can be the car's own: it has just begun to roll, or braked a little too much. That was taken for a
# line, and in a jam the car stood until the driver pressed the gas (simulated). So no stop begins within PULLS_OFF, nor does the car hold there, while...
PULLS_OFF = 1.0          # m
PULLS_BEHIND = 25.0      # m, ...the car ahead is this close,...
PULLS_AFTER = 3.0        # s, ...has been the same one for this long, unlike those that cross the road,...
PULLS_JUMP = 2.0         # m from one frame to the next: another car
PULLS_LEAD = 1.0         # m/s, ...and drives. Without all of that the car would have set off by itself where the driver engages again at a crossing (0e 4:25).
PULLS_WITH = 0.3         # m/s^2 that the model has to ask for before it sets off then. There it asked for 0.15
PULLS_FOR = 4.0          # s that this holds once it has set off: the brakes need 1 s to let go, and the distance to the car ahead can jump meanwhile...
PULLS_STILL = 0.1        # m/s^2, ...while the model asks for this much and the map has no line within PULLS_BEHIND
GREEN_TURN = 30.0        # m, a maneuver of the route this close behind the place explains slowing down at a green light
GREEN_BEHIND = 30.0      # m behind a green light of the map that the car drove through that still belong to it
GIVE_UP_SPEED = 3.0      # m/s, faster than this a stop is called off when the model wants to go...
GIVE_UP_FRAMES = 10      # ...for this long, as when a light turns green
GO_PLANNED = 5.0         # m/s, the slowest point of a plan that goes
LAST_METERS = 0.8        # m/s^2, at least, once the car should stand, or crawls...
LAST_DISTANCE = 3.0      # ...this close to where it should
# Second at a stop sign: once the car ahead has gone, ours moves up to the line and stops there. As it sets off, the slowest place of the plan is its own, which
# was taken for the line: 2 m/s^2 of gas, then as much of the brakes, and it stood 5 to 14 m before the line. Or no stop began until it was 5 m away, at 10 mph
# (simulated). The line is where the map has it, or a little past the bumper of the car that stood there, whatever is nearer
UP_WITHIN = 25.0         # m to the sign, standing
UP_LEAST = 1.0           # m, less is not worth it
UP_OVER = 6.0            # m that the car ahead may stand past the sign, as the map has it
UP_PAST_LEAD = 3.5       # m from the back of the car that stood ahead to where ours stands then
UP_GAS = 1.0             # m/s^2
UP_BRAKE = 1.0           # m/s^2
UP_GAIN = 1.5            # 1/s
UP_LAG = 0.4             # s until the car does what it is asked
STANDING = 0.3           # m/s, as openpilot's own should_stop: held only from here on, or the brakes would clamp
STOOD = 0.5              # s of standing without anybody ahead that is a stop as well
TAP = 1.0                # s, a shorter press of the gas pedal while moving only moves the car up: the stop stays (0000000e, 17:11)...
TAP_SPEED = 3.0          # m/s, ...slower than this
TAP_SLOW = 1.5           # s instead, that slow and that near. He crept with 1.2 s of gas from 5 mph, 8 m before the stop, and the car then pulled off by
# itself: the stop was gone after a second (0000003a, 2:58). Of 31 recorded presses near a stop none of 1.0 to 1.5 s there meant "drive on"
TAP_NO_GAS = (0.1, 0.3)   # m/s^2: after a tap the plan's gas fades out where stopping there takes this much. It gave 0.5 for half a second with 7 m left
TAP_NEAR = 10.0          # m, ...and this close to the line. Or at any speed for a sign that is on the map. Any other stop may be a mistake: a press ends it
AFTER_GAS = 12.0         # m that the driver's gas pedal is good for: the same line doesn't stop the car again
MAP_STALE = 3.0          # s, and...
MAP_SIGN_STALE = 8.0     # ...this long for a sign that the car brakes for already. With 3 s it drove over the line at 15 mph when the map was gone for 4
SIGN_SAME = 3.0          # m

# stops that the map knows, whether the model sees them or not
SIGN_KEEP = 0.4          # m/s^2, go on until it takes less than this. When it begins: SIGN_SOON
SIGN_LATEST = 3.2        # ...and not at all when it is told so late that it takes this much. Then it is the model's, or a mistake
SIGN_SHORT = 2.0         # m before the map's line
SIGN_LAG = 0.2           # s that the car's brakes are behind. The model sees the line come closer than planned, the map's distance alone doesn't show it
# even braking from far away only creeps: from 20 mph and 58 m away it took 13 s, 6 of them below 10 mph, where the driver takes 2. So while there is room to
# spare it brakes more lightly, and evenly from World.firm on
SIGN_LATER = 1.0         # by this much less than evenly, for each m/s^2 that is missing to it
# that alone never catches up before the end, and was hardest at 7 mph. So once it takes about World.firm, it brakes with a little more than that takes, and
# eases off from there: hardest at first, as the driver does
FIRMLY_FROM = 0.4        # m/s^2 before World.firm
# From 12 mph there are only two seconds of that, too few for the brakes to come and go: held back at first, it had to make up for it with 2.0 m/s^2 and
# ended with a jolt (0f 4:05). There the driver takes 1.4. So a stop that begins below 16 mph begins with less, and sooner
FIRM_SLOWLY = ((5.0, 7.0), (1.5, 2.0))  # m/s, m/s^2
FIRMLY = 1.05            # times what it takes
# above 1.2 m/s^2 the Sonata's brakes give up to 0.5 less than asked, and at some stops with less, too, mostly downhill. Left alone that is made up for in
# the last meters: 2.5 m/s^2 at 5 mph. So what was missing is asked for on top while the car is still fast
SHORT_LAG = 8            # frames that the brakes take
SHORT_TIME = 0.5         # s
SHORT_MOST = 0.5         # m/s^2
SHORT_ASKED = 0.8        # m/s^2, from here on. With 1.2, 0.5 was missing unseen from 10 to 6 mph at 0000004a 5:24, and the braking grew up to the end
SHORT_SPEEDS = ((3.0, 5.0), (0.0, 1.0))  # m/s, and the share of it
FIRMLY_UNTIL = 0.25      # of World.firm: the line turned out to be farther away
# and not evenly to the end. In 18 stops of the driver's own without a car ahead the median is 1.9 to 2.0 m/s^2 from 13 down to 4 mph, 1.75 at 2 mph and 1.0
# at 1 mph: 2.7 s below 10 mph, where easing off from 6 mph on took 4.5. This share of it, by speed
SIGN_EASE = ((0.0, 0.3, 1.2), (0.45, 0.5, 1.0))
# on snow the car may brake with less than it is asked for. Then the next stops of the drive begin earlier. The first one can't know: with 1.5 m/s^2 of grip
# it holds the line up to World.firm = 1.35, and with 1.3 up to 1.2. So with the wipers on near freezing, and for a while after, it is as on Gentle. Not in
# the rest of the year: 1.35 on every dry day gave the creeping back (5.4 s below 10 mph instead of 4.8), and rain leaves far more grip than a stop takes
# Snow also lies there with the wipers off, as when setting off again after a break. With 1.5 m/s^2 of grip the first stop with 1.9 slid 5 to 9 m past the
# line, with 1.5 it holds down to 1.3. So when it is freezing that is all until the car has braked with as much. In 100 recorded minutes on dry roads it did
# 50 times, so the first stop or two of a drive are the only ones that take longer
FREEZING = 1.0           # degrees C
UNPROVEN = 1.5           # m/s^2, World.firm until then
PROVEN = (1.5, 4.0)      # m/s^2 that the car has slowed down with. More looks like wheels that lock
PROVEN_TIME = 0.5        # s without a break
PROVEN_FOR = 900.0       # s that it counts
GRIP_MISSING = 0.6       # m/s^2 less in the last 0.3 s than was asked for all of the 0.7 s before. On a dry road the brakes were up to 0.52 short...
GRIP_AT_MOST = 1.6       # m/s^2, ...and still gave this much there: 1.66 of 2.19, 1.74 of 2.24. More than this is enough for our stops
GRIP_FRAMES = 20, 6
GRIP_ASKED = 1.2         # m/s^2, less than that says nothing about the road
GRIP_LEAST = 1.1
GRIP_ABOVE = 3.0         # m/s
GRIP_SHARE = 0.7         # of what it had then
# Brakes that are still building up are no slippery road. On 2027-01-01 (0x4c, 1:24 and 2:38) the request had jumped to 2.2 and the brakes were at 1.2 on
# their way to 1.5 and 2.3: from then on each stop of the drive began far too early, with 0.4, and never took more than 0.8. All six times that this rule spoke
# up in 350 recorded minutes were like that. So both have to be steady, for GRIP_STEADY_FOR, and braking well afterwards proves the road
GRIP_GROWS = 0.15        # m/s^2 that the car's braking may have grown by within half a second...
GRIP_ASKS = 0.3          # ...and the request in the 0.7 s before
GRIP_STEADY_FOR = 0.5    # s
GRIP_FOR = 900.0         # s that one such moment counts. Near freezing the first stops after that are careful again in any case (UNPROVEN)
SIGN_SOON = 0.45         # m/s^2 before World.firm, begin for a sign on the map
# the model itself brakes for a sign from 60 m on: at 12 mph with 25 m left the driver took the gas pedal, three times on 2026-12-29. Once the place where
# the car has to stand is settled, it gets no more than what it takes to stand there
WAIT_NEED = 1.1          # times what stopping there takes: a plan that has to brake harder than this sees something nearer
WAIT_MODEL = (-1.7, -1.2)  # m/s^2, over this the model gets its way, as it may know better
# what stopping there takes, in World.firm, and the share of the model's braking that stays: letting go of it in the middle is felt
WAIT_GIVES = ((0.35, 0.6), (0.0, 0.8))
WAIT_JERK = 1.0          # m/s^3, to let go of what it was braking with
SIGN_BEFORE = 1.5        # m that it plans to stand before the model's place at such a sign, because the brakes answer late...
SIGN_BEFORE_SHARE = 0.25  # ...and no more than this share of what is left, so that the last meters don't get harder
# Where the camera shows that there is room (seen_line.py), the last meters are let go of sooner and the car stands up to 1 m farther.
# At a light only up to a painted line, by up to 2.5 m, and so it begins sooner
ROLL_ON_ROOM = 0.3       # m, less isn't worth it
ROLL_ON_BELOW = 3.0      # m/s. Begun sooner, it only braked later and then harder
ROLL_ON_LIGHT = 6.0      # m/s, the same at a light, and at a sign where there is more room than...
ROLL_ON_MORE = 1.2       # ...this much: begun at 3 m/s the car stood before it had used that
ROLL_ON_MODEL = (-2.4, -1.8)  # m/s^2, over this the model gets its way
ROLL_ON_PLACE = (1.5, 3.5)  # at a light: times what stopping at the model's own place takes, and m/s^2 at most. The car passes that place at a walk, and there
                         # the model asks for ever more: 1.9 m/s^2 at 3 mph at 0000004a 8:54. What it asks for beyond this is for something else
ROLL_ON_LEAST = 0.45     # m/s^2
# With that little it arrives at walking pace so slowly that the brakes let go, and it crawls: 2 s and 0.5 m below 0.8 mph at the red light of 00000054
# 4:24. So the end is braked with what the last meters of any other stop get, see CARRY in smooth_stops.py. Unless that ends it too far before the place
ROLL_IN = ((1.0, 1.6), (LAST_METERS, ROLL_ON_LEAST))  # m/s, m/s^2
ROLL_IN_SHORT = 1.0      # m
ROLL_ON_JERK = 2.0       # m/s^3, at a stop sign, to let go of what the model brakes with: WAIT_JERK left no more than half of the room
# The way to such a place is braked with what it takes, so whatever the brakes give less has to be made up for in the last meter. On 0x54 3:24 (2027-01-01)
# they gave 0.2 of 0.8 m/s^2 at 3.5 mph, and the last meter then took up to 2.5: a jolt. So what is missing is asked for on top at once, and the end has a limit
ROLL_SHORT_ASKED = 0.4   # m/s^2, less than that says nothing
ROLL_SHORT_SLACK = 0.1   # m/s^2 that are only the brakes' delay
ROLL_SHORT_TIME = 0.3    # s
ROLL_SHORT_SPEEDS = ((0.5, 1.0, 2.5, 3.0), (0.0, 1.0, 1.0, 0.0))  # m/s, and the share of it. Above that SHORT_SPEEDS has it, below it the car rolls in
ROLL_END = ((0.3, 1.2, 2.5), (0.8, 1.2, 2.3))  # m/s, m/s^2
# At a stop sign a car that is this much farther than the place to stand crosses in front, or waits across the road. Any car at all took the rest of the
# way back at 0000004f 1:28: one on the crossing road, 19 m ahead, and the brakes clamped half a meter early
ROLL_ON_CLEAR = 6.0      # m
ROLL_ON_ASKS = 2.0       # m before it, until then it looks again whether there is room
ROLL_ON_KNOWN = 8.0      # m before it, at least, the car has to have settled on this stop. At 0c 2:21 he had pressed the gas, and the model's next place,
                         # 3.6 m ahead, was past the crossing road's edge already
SIGN_STEADY = 0.1        # of each new place that the model sees: from picture to picture it jumps by 1 to 2 m, and close to the line each jump was a jolt
# where a plan that only rolls is slowest lies 3 m past the line from 20 to 30 m away, on it from 13 to 18, and 1 to 3 m before it at the end (0e). So take that
# off in the distance, follow it quickly when it comes nearer, and hold the place at the end
SIGN_PAST = ((10.0, 25.0), (0.0, 1.5))  # m to a line that no map knows, m that it is nearer
SIGN_FOLLOW = 0.3        # as SIGN_STEADY, for a place that comes nearer
SIGN_CLOSE = 10.0        # m. From here on it comes nearer by no more than...
SIGN_NEARER = 0.05       # ...this from picture to picture: 2.6 m within 13 m of road (0e 2:57) meant ever more braking, and standing short of the line
# A plan that only rolls there moves its slowest place on with the car: at a sign that the map lacks (0c 1:08) from 1 m before the driver's place, seen from
# 30 m away, to 14 m past it, into the cross street. So it may come nearer, but go away by no more than this. A plan that stands for a while may move it
ROLL_AWAY = 2.0          # m
# But where the map has no line at all, such as the exit of a parking lot, there is nothing to hold it to: at 0x3a 2:52 the place went on by 8 m to where he
# stood, and the car braked with 2.2 m/s^2 for the first guess, 9 m short. He pressed the gas
# On 18 recorded stops of that kind it ended at most 2.3 m past his place, and 5 m nearer to it in two. Not at a sign that the map only expects (0c 1:08)
ROLL_AWAY_BARE = 9.0     # m
# From 50 m away the model has been 9 m short, and the car stopped there, too early, and again at the line
ROLL_NEAR = 30.0         # m, the place counts from here on
ROLL_STANDS = 0.5        # m/s
# m/s, m/s^2: no more than this for the last 2 m, where the model's place is only noise. The model may ask for more
SIGN_END = ((0.3, 1.2, 2.5), (0.9, 1.9, 2.3))
# The same for the speed at which the brakes have answered: at 3 mph the car still slowed down with 2.1 m/s^2, and ended with 1.4 (0e 16:13)
SIGN_END_SOON = ((0.2, 0.8, 1.8), (0.7, 1.4, 2.3))
SIGN_END_LAG = 0.35      # s
END_SPEED = 5.0          # m/s where the road ends and the car has to turn, stop sign or not
LIFT = 0.4               # m/s^2 before a crossing where there should be a stop sign, by the look of the roads, but the map has none
LIFT_START = 1.2         # m/s^2, begin when stopping there would take this much
DISMISSED = 15.0         # m past a sign that the driver's gas pedal is good for
GO_GENTLY = 0.8          # m/s^2 after the gas pedal at a stop sign, for AFTER_GAS. He pressed it to move up and look, and it shot off with 1.65
GO_GENTLY_BELOW = 4.0    # m/s
DISMISS_NEAR = 30.0      # m, it is that sign that the driver means

# the car ahead
LEAD_ROOM = 0.35         # s more behind the car ahead than openpilot keeps, here and in the lead planner
LEAD_GAP = 5.0           # m, standing
LEAD_START = 0.5         # m/s^2
# a car that stands far ahead in town, as in front of a stop sign, is no reason to brake yet: at 20 mph it began 84 m and 9 s before it, and the driver pressed
# the gas five times (00000035, 1:49). On 15 drives the rule began 7 times like this: 4 times he pressed the gas, never the brake
LEAD_START_FAR = ((13.0, 16.5), (1.0, LEAD_START))  # m/s, m/s^2, for a car that...
LEAD_FAR = 4.0           # s, ...is farther than this...
LEAD_FAR_STANDS = 2.0    # m/s, ...and slower than this
LEAD_KEEP = 0.2
LEAD_HARDEST = 2.0
LEAD_EASY = 0.7          # m/s^2, no more than this for the sake of the extra room...
LEAD_SETTLE = 0.35       # 1/s, and no more than this times how much slower that car is: at almost its speed it braked with 0.7, and pulled again after
LEAD_CLOSE = 0.5         # ...and more only to stay out of this many s less than openpilot keeps
# behind a car that stops, the braking began weak and ended hardest: 2.6 m/s^2 at 6 to 10 mph where 1.2 to 1.4 all the way would have done. So it counts on
# that car to go on braking, on its own brakes to answer late, and keeps something to spare that shrinks with the speed: firm first, gentle at the end
LEAD_BRAKES = 0.5        # m/s^2 of the car ahead, from here on it is taken to be stopping...
LEAD_STANDS = 1.5        # m/s, ...and slower than this to have stopped
LEAD_LAG = 0.6           # s
LEAD_STOP_GAP = 3.5      # m, what is left of that at the end comes on top
SPARE_CLOSER = 0.3       # s that stay of Stopping.spare, whatever Closer at Low Speed takes, and only behind a car that a sensor measures
LEAD_COUNTED = 2.0       # m/s^2: more than this it doesn't count on, as hard braking is often just a tap
LEAD_STOP_HARDEST = 2.4  # m/s^2, more is for the planner
# braking evenly to a stop from the first moment on held back too much: 4.6 s behind a car that slowed down it already braked with 0.7 to 1.1, and at 20 mph
# it was still 33 to 43 m back ("a little too cautious", drive 0000001a). So, as at a stop sign: later, and with this much in the end
LEAD_FIRM = 1.5          # m/s^2
LEAD_LATER = 0.6         # share of what is missing to that that it asks for less
# m/s, share: the end stays as it is, and so do fast roads. When we close in fast the camera takes the car ahead for faster than it is, by 6 to 10 m/s in
# recorded drives and more for a standing one in the simulator, so little seems to be needed: from 55 mph all of 30 approaches lost speed later, and 8 of 9
# hits were harder
LEAD_LATER_ABOVE = ((5.0, 9.0, 21.5, 25.0), (0.0, 1.0, 1.0, 0.0))
LEAD_LATER_KNOWN = ((3.0, 4.5), (0.0, 1.0))  # s that the car ahead has been the same one, share: not for one that only just came into view
# s behind it, share. 2 s behind a car that slows down gently the 0.3 m/s^2 that were held back were missing when it then braked hard: 2 hits of 12 instead
# of 1 from 45 mph (simulated). The driver minded the early braking from 2.6 s on
LEAD_LATER_HEADWAY = ((2.4, 3.2), (0.0, 1.0))
LEAD_SAME = 0.1          # share of its distance that the camera's distance may jump by from one frame to the next, and 2 m at least: far away it does
# behind a car that stands the last 2 mph took 2.4 and 3.4 s, with 0.15 to 0.3 m/s^2 (drive 0000001a): rolling up at walking pace. So it ends the stop
FINISH = 0.55            # m/s^2
FINISH_BELOW = 1.0       # m/s
FINISH_WITHIN = 7.5      # m from that car
LEAD_END = ((0.5, 2.5), (0.5, 1.5))  # m/s, m/s^2: no more than this at the end, for the sake of that
# with the gap already short it still pulled at 0.3 to 0.5 m/s^2, and had to brake for it 3 s later
CROWD_ROOM = 0.2         # s more than openpilot keeps: closer than that it pulls no more...
CROWD_CATCH = 0.8        # 1/s, ...than for how much faster that car is
CROWD_JERK = 1.0         # m/s^3
CROWD_ABOVE = 4.0        # m/s. Slower than that it is pulling off, where every car is close
LEAD_HISTORY = 25        # frames of distance, from which the closing speed is checked
# ...where the camera can be wrong: far away. The radar measures the speed itself, and near a car that it says is no slower than ours the distance shrinks
# because the camera goes over from one car to another that cuts in: 1.8 m/s^2 at 60 mph for one that was 2 mph faster (drive 0000001d, 11:41)
LEAD_NEAR = 1.6          # s
LEAD_NEAR_STOP = 10.0    # m, a car this close to where the car would stop is why it stops
LEAD_OVER_LINE = 2.0     # m past our place at a sign, or, if it drives faster than this...
LEAD_LEAVES = 2.5        # m/s
LEAD_LEAVING = -2.0      # ...this
QUEUE_SEEN = 1.0         # s that the same car has been there, while ours still rolls: it stopped 34 m behind one, and stayed when that one drove off (0e 24:30)
QUEUE_FAR = 45.0         # m to a car that stands before a line of the map: that is a queue, however early the model stopped behind it. Held 24 m behind one
QUEUE_LINE = 30.0        # at a red light, ours stood there on green (simulated). And m from that car to the line: a light is on the map where its pole is
# Farther behind than that it held as in the first row, and when the car ahead drove off ours stood until the gas pedal: 11 and 16 m behind, 2 of 8 stops
# (simulated). On five real drives 4 of 17 stops behind a car were over 10 m. So the car it came behind, standing this close, is a queue if the map has no
# line between
LEAD_QUEUE = 25.0        # m
FOLLOWED = 2.0           # s of driving behind it. Its distance may jump: from 18 to 12.5 m as ours came to a stop, and it was held after all (simulated)
LEAD_LOST = 3.0          # s that a standing car ahead still counts after the camera lost it. Behind one it did so for up to 1.4 s at a time

# a model that brakes lightly for something far away that nothing else knows of. Of nine brakings for nothing on the first drives four were this: it saw a
# stop 80 m ahead for 1 to 3 s, and then it didn't. Until it has meant it for a while the car only lifts off
CALM_LIFT = -0.2         # m/s^2
CALM_FOR = (1.5, 2.5)    # s, from the first to the second the model gets its way
CALM_MODEL = (-1.0, -0.7)  # m/s^2, and at once where it asks for more than this
CALM_NEED = (1.1, 1.5)   # m/s^2, or where what it sees is so near that it takes this much
CALM_SPEED = 8.0         # m/s, below it the model is never questioned

# down to a lower set speed, or back to it after the gas pedal. The planner takes 0.5 m/s^2 for any 1 mph, of which the car made 0.8 and went below the speed
COAST = 0.15             # m/s^2 for each m/s too fast, up to the planner's 0.5

# not dawdling
FLOOR_PUSH = ((2.5, 4.5), (0.4, 0.7))  # m/s, m/s^2: at most this, by how much is missing. After a stop sign with 35 mph set, 0.4 took 16 s from 24 to 30 mph
# where a lot is missing on a free road, up to this much more, by m/s that are missing and by speed: the car ahead has turned off, or he set 45 at 16 mph.
# Bryan's own foot gives 1.0 m/s^2 in the middle from 18 to 35 mph, 0.8 to 50 and 0.7 above, on five drives; openpilot gave 0.3 from 18 to 25 mph
FLOOR_MORE = ((5.0, 9.0), (0.0, 0.3))
FLOOR_MORE_AT = ((13.0, 21.0), (1.0, 0.0))
FLOOR_GAIN = 0.5         # 1/s. With 0.25 from 0.7 on it gave 0.1 to 0.2 m/s^2 with 3 to 4 mph missing, and every rise took that: 0x3a 8:20 to 9:15
FLOOR_ENOUGH = 0.3       # m/s under it is close enough...
FLOOR_ALL = 0.7          # ...and from here on all of the push counts. In between a share of it, or the smallest push would take away what the model brakes
FLOOR_BEND = (1.0, 1.6)  # m/s^2 sideways, now or within FLOOR_BEND_SOON: less push, and none at the second. He lets the car be slower in a bend
FLOOR_BEND_SOON = 2.0    # s
FLOOR_JERK = 0.4         # m/s^3 on, and twice that off. A car ahead, a stop, a turn or a model that brakes ends it at once
FLOOR_SPEED = 8.0        # m/s. From 5.5 on was tried on 50 recorded minutes: no faster, and it pushed just before braking for turns...
# ...but from FLOOR_SLOW on where FLOOR_FAR is missing: with 45 mph set the model stayed at 17 mph on an empty road (simulated)
FLOOR_SLOW, FLOOR_FAR = 6.5, 9.0  # m/s
# A car that we followed has turned off: it slowed ours to 12 mph, which is below FLOOR_SLOW, and one in six crept there for 8 s on an empty road (simulated).
# So for a while after it the push begins sooner and grows faster. Not after one that was nearly standing: the camera loses those for a moment
FLOOR_LEFT = 10.0        # s
FLOOR_LEFT_DRIVES = 2.5  # m/s that it still drove when it was last seen
FLOOR_LEFT_SLOW = 4.5    # m/s, in place of FLOOR_SLOW
FLOOR_LEFT_JERK = 0.8    # m/s^3, in place of FLOOR_JERK
FLOOR_CLEAR = 1.5        # s without any reason
FLOOR_MODEL = -0.6       # m/s^2, a model that brakes more than this has a reason
FLOOR_FADE = (-0.5, -0.2)  # m/s^2, over about a second: less push the more the model objects, and none at the first. A plain limit would surge
# Where the model asks only for a touch less all the time, the car stayed 1 to 1.5 mph under the set speed (0f 6:05). So there it pushes from closer on:
FLOOR_TOUCH = (-0.3, -0.1)  # m/s^2, in place of FLOOR_FADE...
FLOOR_CLOSER = (0.1, 0.4)   # m/s, ...and of FLOOR_ENOUGH and FLOOR_ALL. What the model brakes for stays with the model
FLOOR_PLAN = 0.85        # and so has one that plans to come down to this share of the speed
FLOOR_TURN = 200.0       # m to the route's next maneuver
FLOOR_HINT = 0.2         # the camera's certainty of a car ahead
FLOOR_LEAD = 2.4         # s behind a car that is not slower: then the road is clear enough. With 4.0 nobody closed the gap in between: the model asked for
#                          nothing, and behind traffic that slows down and speeds up again 2 s grew to 4 and more (simulated). The lead planner has its say
FLOOR_REACH = 10.0       # s of road ahead that the map has to know. Where it doesn't, a stop sign that the model hasn't seen yet would be sped up to
# never faster than a speed from which everything that the map knows ahead can be reached without braking hard
EASE_BEND = 0.5          # m/s^2 to a bend of the map...
EASE_LATERAL = 2.6       # ...at this much sideways by the map's own radius, which is about 1.7 in truth
BEND_LATERAL = 2.1       # a bend of the map that gives less than this is no reason to slow down
EASE_LINE = 0.5          # m/s^2 to a stop sign, light, yield, crossing, or the end of the road
LINE_BEFORE = 10.0       # m
OVER_LIMIT = 4.5         # m/s over the map's speed limit, where the push ends whatever is set


EASE_SPEEDS = np.linspace(0.0, 45.0, 451)
EASE_AWAY = np.concatenate(([0.0], np.cumsum(np.diff(EASE_SPEEDS ** 2) / 2 / np.interp((EASE_SPEEDS[1:] + EASE_SPEEDS[:-1]) / 2, *SIGN_EASE))))


def eased(v: float) -> tuple[float, float]:
  """For a stop that lets go toward the end: (m that it takes from this speed with 1 m/s^2 at its hardest, the share of its hardest braking now)"""
  return float(np.interp(v, EASE_SPEEDS, EASE_AWAY)), float(np.interp(v, *SIGN_EASE))


@dataclass(frozen=True)
class Line:
  """Something on the map that may stop us"""
  distance: float                   # m
  kind: str = "stopSign"            # or signal, yield, railroad
  sure: bool = True                 # a stop sign, and it is for us
  ends: bool = False                # not sure, but the road ends there and the car has to turn
  learned: bool = False             # on no map: the car has stopped there before. If it isn't sure, that was once, and it only slows down
  green: bool = False               # one of those, called off: the camera sees a green light there


@dataclass(frozen=True)
class Bend:
  """A bend of the road on the map"""
  start: float                      # m
  end: float
  radius: float


@dataclass
class World:
  """What there is to know in one frame."""
  v: float
  a_model: float                    # the model's own request, before anything is added
  v_set: float
  x: np.ndarray                     # the model's plan at T: meters, m/s, radians/s
  speeds: np.ndarray
  yaw_rates: np.ndarray
  roll: float = 0.0
  leads: tuple = ()                 # (distance, speed) of the cars that radard is sure of
  measured: bool = False            # the radar has the first of them, not only the camera
  lead_accels: tuple = ()           # m/s^2 of the same cars
  a: float = 0.0                    # our own
  hint: float = 0.0                 # the camera's certainty of a car ahead, before radard believes it
  follow: float = 1.45              # s that openpilot keeps to the car ahead
  busy: bool = False                # the driver signals, steers or uses the gas, a lane change is under way, or the planner already eases off
  turn: float = math.inf            # m to the route's next maneuver
  lines: tuple = ()                 # Line, from the map
  bends: tuple = ()                 # Bend, from the map
  reach: float = 0.0                # m of road ahead that the map answers for: no bend there means straight. 0 without a map
  limit: float = 0.0                # m/s, the map's speed limit, 0 where it doesn't say
  firm: float = 1.5                 # m/s^2 that a stop may take, and...
  slippery: bool = False            # wipers on and near freezing
  spare: float = 1.0                # s that are kept behind a car that is stopping: driving_mode.py
  farther: Callable[[float, float], float] = lambda stop, learned: 0.0  # m that the car may stand after the model's place at a stop sign, m ahead: seen_line.py
  to_light: Callable[[float], float | None] = lambda stop: None  # m to where it may stand at a red light whose painted line is surely seen, or None
  green: Callable[[float], bool] = lambda distance: False  # whether the camera sees a green light there, m ahead, and no red one: seen_lights.py
  red: Callable[[float], bool] = lambda distance: False    # or a red one that is for us


@dataclass
class Settings:
  stop: bool = True
  even: bool = True
  curve: bool = True
  lead: bool = True
  floor: bool = True
  calm: bool = True
  coast: bool = True
  line: bool = True

  PARAMS = {"stop": "WhiskersFullStop", "even": "WhiskersEarlyBraking", "curve": "WhiskersCurveSpeed", "lead": "WhiskersLeadRoom",
            "floor": "WhiskersKeepSpeed", "calm": "WhiskersCalmModel", "coast": "WhiskersCoastDown",
            "line": "WhiskersStopAtLine"}

  @classmethod
  def read(cls, params: Params) -> Settings:
    return cls(**{name: features.on(params, param) for name, param in cls.PARAMS.items()})

  @property
  def any(self) -> bool:
    return any(getattr(self, name) for name in self.PARAMS)


@dataclass
class Demand:
  """One reason to slow down, with its own memory, so that one bad frame starts nothing."""
  start: float
  keep: float
  recent: list = field(default_factory=list)
  active: bool = False

  def update(self, need: float) -> float:
    """need: m/s^2 of braking. Returns what is asked for, 0 for nothing."""
    self.recent = [*self.recent[-(AGREED - 1):], need]
    agreed = min(self.recent) if len(self.recent) == AGREED else 0.0
    middle = float(np.median(self.recent))
    was, self.active = self.active, agreed >= self.start or (self.active and middle >= self.keep)
    return (middle if was else agreed) if self.active else 0.0  # once it goes on, one frame without doesn't let the brakes off


def tap_time(v: float, at: float) -> float:
  """s, a shorter press of the gas pedal than this is a tap. at: m to the stop"""
  return TAP_SLOW if v < TAP_SPEED and at < TAP_NEAR else TAP


class Approach:
  def __init__(self, settings: Settings, dt: float):
    self.on, self.dt = settings, dt
    self.past_line = 0.0  # m that are left of the driver's gas pedal
    self.dismissed = 0.0  # m ahead of the car up to which the map's stops don't count: the driver went on with the gas pedal
    self.go_gently = 0.0  # m that are left of setting off gently
    self.tapped = False   # the driver has moved the car up with a tap, and the stop is still to come
    self.gas_for = 0.0    # s that the driver has pressed the gas pedal
    self.grip = math.inf  # m/s^2, the most that the car had when it fell short, until the brakes prove the road or for GRIP_FOR
    self.grip_left = self.grip_short = 0.0  # s
    self.odometer = 0.0
    self.green_at = -math.inf  # where the car last drove through a green light of the map
    self.moved = False    # driven by WhiskersPilot since it was engaged: only then a stop is one it made
    self._clear()

  def _clear(self) -> None:
    self.demands = {"even": Demand(EVEN_START, EVEN_KEEP), "curve": Demand(CURVE_START, EVEN_KEEP), "lead": Demand(LEAD_START, LEAD_KEEP),
                    "sign": Demand(World.firm - SIGN_SOON, SIGN_KEEP), "junction": Demand(LIFT, LIFT)}
    self.asked = dict.fromkeys((*self.demands, "stop"), 0.0)
    self.stop_at: float | None = None  # m left to where the car has to stand. None: no stop is being made
    self.by_sign = False               # and that is at a stop sign on the map, which only the driver calls off, or a green light at a learned one
    self.sign: Line | None = None      # the one on the map that the car slows down for
    self.unmapped = False              # at a place where the map knows the road and has nothing
    self.history: deque[tuple[float, float]] = deque(maxlen=GRIP_FRAMES[0])  # m/s^2 of braking that was asked for, and that the car had
    self.asks: deque[float] = deque(maxlen=SHORT_LAG)  # m/s^2 that the last frames asked for
    self.short = 0.0                   # m/s^2 that the brakes gave less
    self.roll_short = 0.0              # the same, for the last meters to a place farther than the model's
    self.last = 0.0                    # what was asked for in the frame before
    self.stands_at: float | None = None  # by the odometer, see _roll_on. -1: not at this one
    self.room = 0.0                    # m, how much farther that is than the model's place, at a stop sign
    self.to_paint = False              # and that is before the painted line of a light
    self.rolled_on = False             # it has braked for such a place in this stop
    self.known_from = 0.0              # m to this stop when the car settled on it
    self.waits: float | None = None    # m/s^2, the least that the model may ask for on the way there
    self.marks: deque[tuple[float, float]] = deque()  # (m driven, m from the start to the plan's slowest place), while that looks like a line
    self.missed = 0
    self.fixed = False                 # the stop was settled by that
    self.nearest: float | None = None  # m from the start to that place, the nearest it has been: ROLL_AWAY
    self.level = 0.0                   # and where it is now, without the jumps
    self.full = 0                      # frames in a row with a plan that stands
    self.firmly = False                # it has begun to brake with World.firm for the line
    self.kept = 0.0                    # m/s^2 that it braked evenly with when that became a stop at a line
    self.stop_seen = self.roll_seen = self.go_seen = self.bent = 0  # frames in a row. roll_seen: those of stop_seen that only slow down there
    self.holding = False
    self.stood = self.clear_for = 0.0
    self.doubted = self.questioned = 0.0  # s that a slowdown, or a braking of the model, without a reason on the map has lasted
    self.added = 0.0                   # what floor() puts on top of the model's request
    self.push = self.feels = 0.0       # feels: the model's request over the last second
    self.lead_left = 0.0               # s that a standing car ahead still counts
    self.led_for = 0.0                 # s that the car ahead has been the same one...
    self.followed = 0.0                # s that it has driven behind a car, whatever its distance does: a car beyond a crossing isn't one we came behind
    self.left = 0.0                    # s left in which a car that we followed counts as just gone
    self.led_at = math.inf             # ...and m to it in the last frame
    self.known_for = 0.0               # the same, with jumps as large as the camera makes far away
    self.pulling = 0.0                 # s left of setting off behind it
    self.up_to: float | None = None    # on the odometer, where the car stands next: it moves up to a stop sign's line
    self.out: float | None = None      # what cap() asks for, also while it eases off
    self.reason = "nothing"
    self.curve_speed = 0.0
    self.gas: float | None = None  # m/s^2 of gas that a bend leaves, None: as much as planned
    self.lead_history: list[tuple[float, float]] = []
    self.lead_brakes: list[float] = []
    self.pull: float | None = None     # m/s^2, what it may pull with behind a car that is too close

  def reset(self, v_ego: float = 0.0, gas: bool = False, lines: tuple = ()) -> None:
    """The driver has the speed. Called with every frame of it."""
    self.history.clear()
    self._drive_on(v_ego)
    self.gas_for = self.gas_for + self.dt if gas else 0.0
    if gas and v_ego > STANDING and not self.holding and self._only_a_tap(v_ego, lines):
      sign, slowing = self.sign, self.demands["sign"].active
      stop = self.stop_at, self.by_sign, self.unmapped, self.fixed
      self._clear()
      self.stop_at, self.by_sign, self.unmapped, self.fixed = stop
      self.sign, self.demands["sign"].active = sign, slowing
      self.moved = self.tapped = True
      return
    if gas:
      self.past_line = AFTER_GAS
      # self.sign is the next one on the map at any distance: it is meant only while the car slows down for it. Without that, the gas pedal 765 m before a
      # stop sign waved it through (2026-12-29), and the car rolled over the line
      slowing = [self.sign.distance] if self.sign is not None and self.demands["sign"].active else []
      meant = slowing + [line.distance for line in lines if line.distance < DISMISS_NEAR]
      self.dismissed = max([self.dismissed, *(distance + DISMISSED for distance in meant)])
      if self.by_sign or any(line.sure and line.kind == "stopSign" and -2.0 < line.distance < AFTER_GAS for line in lines):
        self.go_gently = AFTER_GAS
    self.moved = self.tapped = False
    self._clear()
    self.clear_for = FLOOR_CLEAR if gas else 0.0  # who presses the gas has seen that the road is clear, and wants to go faster

  def _only_a_tap(self, v_ego: float, lines: tuple) -> bool:
    """Whether a short press of the gas pedal leaves the stop as it is"""
    at = self.stop_at if self.stop_at is not None else self.sign.distance if self.sign is not None and self.demands["sign"].active else None
    if at is None or at <= 0.0:
      return False
    # at a learned place the pedal is how the driver corrects the car
    known = any(line.kind == "stopSign" and line.sure and not line.learned and abs(line.distance - at) < MAP_NEAR for line in lines)
    return self.gas_for < tap_time(v_ego, at) and (known or (v_ego < TAP_SPEED and at < TAP_NEAR))

  @property
  def stops(self) -> tuple[float, ...]:
    """m to where it means to stand, also before it begins to brake for that: a stop sign on the map, and what the model plans. For seen_stops.py"""
    sign = self.sign if self.on.stop and self.sign is not None and self.sign.sure and self.sign.kind == "stopSign" else None
    return (*((sign.distance - SIGN_SHORT,) if sign is not None else ()), *((self.stop_at,) if self.stop_at is not None else ()))

  @property
  def expects(self) -> float | None:
    """m to a stop sign that the map only expects, as where the road ends, and that it slows down for in time. For seen_stops.py"""
    sign = self.sign
    return sign.distance - SIGN_SHORT if self.on.stop and sign is not None and not sign.sure and sign.kind == "stopSign" else None

  @property
  def stands(self) -> float | None:
    """m to where it stands with the room that the camera shows, None where that isn't farther than the model's place. For seen_stops.py"""
    return max(self.stands_at - self.odometer, 0.0) if self.stands_at is not None and self.stands_at >= 0.0 else None

  def _drive_on(self, v: float) -> None:
    driven = max(v, 0.0) * self.dt
    self.odometer += driven
    self.go_gently = max(self.go_gently - driven, 0.0)
    self.past_line, self.dismissed = max(self.past_line - driven, 0.0), max(self.dismissed - driven, 0.0)
    if self.stop_at is not None:
      self.stop_at = max(self.stop_at - driven, 0.0)

  def _ahead(self, w: World) -> list[Line]:
    """What the map has on the way that the driver hasn't waved through"""
    return [line for line in w.lines if line.distance > max(self.dismissed, -2.0)]

  def _at_line(self, w: World, where: float) -> bool:
    """Whether the car stops there for a stop sign, the end of the road or a light, by the map. Lights were braked for evenly from far away: 6.4 s below
    10 mph at a red one where the driver takes 2.7 (0e 17:40)"""
    near = {line.kind for line in self._ahead(w) if abs(line.distance - where) < MAP_NEAR}
    return "stopSign" in near or "signal" in near

  def _in_the_way(self, w: World, light: bool) -> bool:
    """Whether a car ahead is a reason not to go on to the line. At a light any is"""
    if light or self.stop_at is None:
      return bool(w.leads)
    place = self.stands_at - self.odometer if self.stands_at is not None and self.stands_at >= 0.0 else self.stop_at
    return any(distance < place + ROLL_ON_CLEAR for distance, _ in w.leads)

  def _roll_on(self, w: World) -> float | None:
    """m to where the car stands at a stop sign, if that is farther than the model's place"""
    near = {line.kind for line in self._ahead(w) if abs(line.distance - (self.stop_at or 0.0)) < MAP_NEAR}
    # near the light the map may name something else for a moment: 00000040 2:43 had a yield sign there from 3 m before the model's place on
    light = near == {"signal"} or (self.to_paint and "stopSign" not in near)
    if (not self.on.line or self.stop_at is None or self.holding or self._in_the_way(w, light) or w.v > ROLL_ON_LIGHT
        or not (light or near == {"stopSign"})):
      self.stands_at, self.to_paint, self.room = None, False, 0.0
      return None
    if light:
      room = w.to_light(self.stop_at)
      if self.to_paint and room is not None:
        self.stands_at = min(self.stands_at, self.odometer + room)  # seen from nearer its place is known better, but never farther than at first
      elif self.stop_at > ROLL_ON_ASKS:  # a line that is gone again was none
        self.to_paint = room is not None and room - self.stop_at > ROLL_ON_ROOM and self.known_from >= ROLL_ON_KNOWN
        self.stands_at = self.odometer + room if self.to_paint else -1.0
      elif self.stands_at is None:
        self.stands_at = -1.0
      return max(self.stands_at - self.odometer, 0.0) if self.stands_at >= 0.0 else None
    if self.stands_at is None or self.stop_at > ROLL_ON_ASKS:  # the road there comes into sight only now
      learned = min((line.distance for line in self._ahead(w) if line.learned and line.sure and abs(line.distance - self.stop_at) < MAP_NEAR), default=0.0)
      more = w.farther(self.stop_at, learned) if self.known_from >= ROLL_ON_KNOWN else 0.0
      if more > self.room + ROLL_ON_ROOM and (w.v <= ROLL_ON_BELOW or more > ROLL_ON_MORE):
        self.stands_at, self.room = self.odometer + self.stop_at + more, more
      elif self.stands_at is None:
        self.stands_at = -1.0
    return max(self.stands_at - self.odometer, 0.0) if self.stands_at >= 0.0 else None

  def _firm(self, w: World) -> float:
    return min(w.firm, GRIP_SHARE * self.grip, math.inf if self.firmly else float(np.interp(w.v, *FIRM_SLOWLY)))

  def _feel(self, w: World) -> None:
    """Whether the car brakes with what it is asked for"""
    self.history.append((self.last, -w.a))
    self.asks.append(self.last)
    asked = self.asks[0]
    missing = float(np.clip(asked + w.a, 0.0, SHORT_MOST)) if len(self.asks) == SHORT_LAG and min(self.asks) > SHORT_ASKED else 0.0
    self.short += (missing - self.short) * self.dt / SHORT_TIME
    least = min(self.asks)  # not the newest: brakes that are still building up give no less than they should
    missing = float(np.clip(least + w.a - ROLL_SHORT_SLACK, 0.0, SHORT_MOST)) if len(self.asks) == SHORT_LAG and least > ROLL_SHORT_ASKED else 0.0
    self.roll_short += (missing - self.roll_short) * self.dt / ROLL_SHORT_TIME
    if w.v < GRIP_ABOVE:
      self.history.clear()
    if len(self.history) == self.history.maxlen:
      asked = min(asked for asked, _ in list(self.history)[:-GRIP_FRAMES[1]])
      has = max(has for _, has in list(self.history)[-GRIP_FRAMES[1]:])
      steady = self._grip_is_steady()
      short = steady and asked > GRIP_ASKED and has < GRIP_AT_MOST and asked - has > GRIP_MISSING
      self.grip_short = self.grip_short + self.dt if short else 0.0
      if self.grip_short >= GRIP_STEADY_FOR - self.dt / 2:
        self.grip, self.grip_left = min(self.grip, max(has, GRIP_LEAST)), GRIP_FOR
    else:
      self.grip_short = 0.0

  def _grip_is_steady(self) -> bool:
    """Neither the request nor the brakes are still building up"""
    asked, has = zip(*self.history, strict=True)
    return asked[-GRIP_FRAMES[1] - 1] - asked[0] <= GRIP_ASKS and sum(has[-4:]) / 4 - sum(has[6:10]) / 4 <= GRIP_GROWS

  def grips(self, proven: bool) -> None:
    """With every plan, also while the driver has the speed. proven: the car just slowed down well, whoever braked"""
    self.grip_left = max(self.grip_left - self.dt, 0.0)
    if proven or (self.grip_left <= 0.0 and math.isfinite(self.grip)):
      self.grip, self.grip_left = math.inf, 0.0

  def _later(self, w: World, even: float) -> float:
    """What to brake with at a stop sign, where braking evenly from here takes this much"""
    return even * FIRMLY if self.firmly else max(even - SIGN_LATER * max(self._firm(w) - even, 0.0), 0.0)

  def _go_on(self, w: World, even: float, where: float) -> float:
    """The same where the car already brakes evenly, as for a bend before the light: in front of a red light it doesn't let go of that to brake later.
    At 0000004a 8:40 it let go at 25 mph, 80 m before one that it had seen red for 3 s, rolled for 2 s, and then took 1.6 m/s^2"""
    if even < EVEN_KEEP or w.leads or not w.red(where):
      self.kept = 0.0
    return max(self._later(w, even), min(even, self.kept))

  @staticmethod
  def _straight(w: World, where: float) -> bool:
    """Whether the plan goes straight on to its slowest place and past it, and no turn of the route is there"""
    past = min(int(np.searchsorted(w.x, where + STRAIGHT_PAST)) + 1, len(T))
    heading = np.cumsum(np.diff(T[:past]) * (w.yaw_rates[1:past] + w.yaw_rates[:past - 1]) / 2)
    return not w.busy and abs(w.turn - where) > STRAIGHT_TURN and (len(heading) == 0 or float(np.abs(heading).max()) < STRAIGHT)

  @staticmethod
  def _straight_there(w: World, where: float) -> bool:
    """Whether the plan is straight around its slowest place, however the road gets there"""
    heading = np.concatenate(([0.0], np.cumsum(np.diff(T) * (w.yaw_rates[1:] + w.yaw_rates[:-1]) / 2)))
    turned = np.interp([where - FIXED_AROUND, where + FIXED_AROUND], np.maximum.accumulate(w.x), heading)
    return not w.busy and abs(w.turn - where) > STRAIGHT_TURN and abs(float(turned[1] - turned[0])) < FIXED_BEND

  @staticmethod
  def _bare_bends(w: World) -> list[Bend]:
    """The map's tight bends without anything to stop for, also not a sign that the car is past by the map: it may be a few meters off"""
    return [bend for bend in w.bends if bend.radius < BARE_BEND and not any(
      line.kind != "railroad" and -MAP_NEAR < line.distance - bend.start and line.distance - bend.end < MAP_NEAR for line in w.lines)]

  def _in_bend(self, w: World, where: float) -> bool:
    return any(bend.start - BARE_BEND_SOON < where < bend.end for bend in self._bare_bends(w))

  def _marked(self, w: World, slowest: float, where: float) -> float | None:
    """m to a place on the road that the model slows down for, and that isn't a corner. None: there is none, or not for sure yet"""
    if (slowest < min(FIXED_PLANNED, STOP_SLOWER * w.v) and w.speeds[-1] > slowest + STRAIGHT_ON and where < FIXED_WITHIN and w.v < FIXED_ENTRY
        and self._straight_there(w, where)):
      self.marks.append((self.odometer, self.odometer + where))
      self.missed = 0
    else:
      self.missed += 1
      if self.missed > FIXED_MISSES:
        self.marks.clear()
      return None
    while self.odometer - self.marks[0][0] > FIXED_DRIVEN[1]:
      self.marks.popleft()
    if len(self.marks) < FIXED_FRAMES or self.odometer - self.marks[0][0] < FIXED_DRIVEN[0]:
      return None
    places = np.array([place for _, place in self.marks])
    half = FIXED_FRAMES // 2
    drift = float(np.median(places[-half:]) - np.median(places[:half]))
    if float(np.std(places)) > FIXED_SPREAD or abs(drift) > FIXED_DRIFT or drift > FIXED_AWAY * (len(places) - half) * self.dt:
      return None
    return float(np.median(places[-FIXED_FRAMES:])) - self.odometer

  # *** what there is to slow down for: m/s^2 of braking, 0 for nothing ***

  @staticmethod
  def _planned(w: World) -> tuple[float, float, float]:
    """(m/s^2 that it takes to slow down evenly for what the model plans, m to the farthest place where it takes that, the speed it plans there)"""
    x, planned = w.x[PLAN_FROM:], np.maximum(w.speeds[PLAN_FROM:], 0.0)
    # in a tight bend of the map without anything to stop for, 3 mph planned from far away isn't what it takes: the driver took these at this much sideways.
    # The model may still come down to what it wants, by itself
    if not (w.leads or w.hint > FLOOR_HINT or w.busy):
      for bend in Approach._bare_bends(w):
        begins = bend.start - BARE_BEND_SOON
        if begins < x[planned.argmin()] < bend.end:  # also on the way there, where the plan is slow already
          easy = np.sqrt(REASON_BEND * bend.radius + 2 * BARE_BEND_EASY * np.maximum(begins - x, 0.0))
          planned = np.where(x < bend.end, np.maximum(planned, easy), planned)
    needs = np.where(planned < w.v - WORTH, (w.v ** 2 - planned ** 2) / (2 * np.maximum(x, 3.0)), 0.0)
    most = int(np.flatnonzero(needs >= 0.9 * needs.max())[-1] if needs.any() else planned.argmin())
    return float(needs.max()), float(x[most]), float(planned[most])

  def _waved(self, w: World, where: float) -> bool:
    """Whether a slowdown there is only the model's hesitation at a light of the map that the camera sees green, or in the junction behind it: 6 to 11 s of
    braking down to 13 mph after it had turned, and a stop behind it (simulated). The model may still do it, but nothing is added. Not if it plans to stand,
    or if there is a turn, a car or a stop sign"""
    if (float(w.speeds.min()) <= STOP_PLANNED_BARE or w.busy or w.leads or w.turn < where + GREEN_TURN
        or any(line.kind == "stopSign" and abs(line.distance - where) < MAP_NEAR for line in self._ahead(w))):
      return False
    return (any(line.kind == "signal" and abs(line.distance - where) < MAP_NEAR and w.green(line.distance) for line in self._ahead(w))
            or where < self.green_at + GREEN_BEHIND - self.odometer)

  def _even(self, w: World) -> float:
    need, where, planned = self._planned(w)
    if self._waved(w, where):
      need = 0.0
    if self.on.stop and planned < STOP_PLANNED_MAP and (self._at_line(w, where) or (self.unmapped and self.stop_at is not None)):
      need = self._go_on(w, need, where)
    else:
      self.kept = self.asked["even"]
    self.doubted = min(self.doubted + self.dt, SURE_AFTER) if need > EVEN_KEEP else max(self.doubted - self.dt, 0.0)
    if w.leads and where >= w.leads[0][0] - LEAD_NEAR_STOP:
      need = self._behind_later(w, need) * self._not_leaving(w, where)
    if where > w.reach or self._explained(w, where, planned):
      return need
    return need * float(np.interp(self.doubted, [0.5, SURE_AFTER], [0.0, 1.0]))

  @staticmethod
  def _not_leaving(w: World, where: float) -> float:
    """How much a slowdown counts that the model plans behind the car ahead: nothing while that car drives away from ours"""
    if not w.leads or not w.lead_accels or where < w.leads[0][0] - LEAD_NEAR_STOP:
      return 1.0  # a stop of our own, before that car
    soon = w.leads[0][1] + min(w.lead_accels[0], 0.0) * EVEN_LEAD_SOON
    return float(np.interp(soon - w.v, *EVEN_LEAD))

  def _explained(self, w: World, where: float, planned: float) -> bool:
    """Whether anything that is known makes sense of slowing down to this speed at this distance."""
    before, after = REASON_NEAR
    return (bool(w.leads) or w.hint > FLOOR_HINT or w.busy or w.turn < where - before
            or any(before < line.distance - where < after for line in w.lines)
            or any(bend.start < where + after and bend.end > where + before and REASON_BEND * bend.radius < min(planned + WORTH, w.v) ** 2
                   and BEND_LATERAL * bend.radius < (w.v + CURVE_MARGIN) ** 2 for bend in w.bends))

  def _curve(self, w: World) -> float:
    x, planned = w.x[:CURVE_POINTS], np.maximum(w.speeds[:CURVE_POINTS], 3.0)
    allowed = self._curve_speeds(w)[:CURVE_POINTS]
    self.curve_speed = float(allowed.min())
    allowed = allowed * np.where(T[:CURVE_POINTS] < OUT_WITHIN, np.interp(w.a_model, OUT_MODEL, (1.0, OUT_FASTER)), 1.0)
    # nothing gets slower at once: a bend that is here already counts as a second away
    need = np.where(allowed < np.maximum(w.v, planned) - CURVE_MARGIN, (w.v ** 2 - allowed ** 2) / (2 * np.maximum(x, max(8.0, w.v))), 0.0)
    worth = np.interp(w.v / allowed, *CURVE_WORTH)
    return float(np.clip(need, 0.0, np.minimum(CURVE_HARDEST[:CURVE_POINTS], worth)).max())

  def _easy_gas(self, w: World, planned: float) -> float:
    """The plan's gas, no more than the bends ahead let the car keep"""
    speeds = np.sqrt(self._curve_speeds(w)[:CURVE_POINTS] ** 2 + 2 * GAS_EASE * np.maximum(w.x[:CURVE_POINTS], 0.0))
    most = max((float(speeds.min()) + GAS_OVER - w.v - max(w.a, 0.0) * GAS_LAG) / GAS_TIME, 0.0)
    was = self.gas if self.gas is not None else planned
    self.gas = float(np.clip(min(planned, most), was - GAS_JERK[0] * self.dt, was + GAS_JERK[1] * self.dt)) if most < planned or was < planned else None
    return planned if self.gas is None else max(min(planned, self.gas), 0.0)

  @staticmethod
  def _curve_speeds(w: World, less: float = 0.0) -> np.ndarray:
    """The speed for each point of the plan at which the bend there gives as much sideways as it may, less: m/s^2 less than that.
    A banked road takes or gives its share."""
    curvature = w.yaw_rates / np.maximum(w.speeds, 3.0)
    lateral = LATERAL
    if w.reach > 0.0:
      bend = np.zeros(len(T))
      for b in w.bends:
        bend = np.where((w.x > b.start - BEND_REACH) & (w.x < b.end + BEND_REACH), np.maximum(bend, 1.0 / max(b.radius, 5.0)), bend)
      size = np.abs(curvature)
      both = np.minimum(np.sqrt(size * bend), MODEL_AT_LEAST * size)
      known = w.x < w.reach
      both = size + BEND_FROM * (np.maximum(both, 0.8 * size) - size)
      curvature = np.where(known & (bend > 0.0), np.sign(curvature) * both, curvature)
      wider = 0.0 if w.slippery else np.interp(1.0 / np.maximum(np.abs(curvature), 1e-5), *WIDER)
      lateral = np.where(known, np.where(bend > 0.0, LATERAL_MAP + wider, LATERAL_NO_BEND), LATERAL)
    if not w.slippery:
      lateral = lateral + np.interp(1.0 / np.maximum(np.abs(curvature), 1e-5), *WIDE) * (1.0 - BANK_FROM)
    lateral = lateral - less
    banked = np.clip(lateral + np.sign(curvature) * ACCELERATION_DUE_TO_GRAVITY * w.roll * BANK_FROM, BANK_SHARE[0] * lateral, BANK_SHARE[1] * lateral)
    banked = np.minimum(banked, MOST_LATERAL)
    return np.maximum(np.sqrt(banked / np.maximum(np.abs(curvature), 1e-5)), CURVE_MIN)

  def _lead(self, w: World) -> float:
    need = 0.0
    self.lead_history = [*self.lead_history[-(LEAD_HISTORY - 1):], (w.leads[0][0], w.v)] if w.leads else []
    for i, (distance, speed) in enumerate(w.leads):
      speed = max(min(speed, self._lead_speed(speed, w.v, w.measured)) if i == 0 else speed, 0.0)
      if speed < w.v:
        room, close = (distance - LEAD_GAP - max(w.follow + more, 0.5) * speed for more in (LEAD_ROOM, -LEAD_CLOSE))
        need = max(need, *(min((w.v - speed) ** 2 / (2 * max(left, 1.0)), most)
                           for left, most in ((room, min(LEAD_EASY, LEAD_SETTLE * (w.v - speed))), (close, LEAD_HARDEST))))
    return max(min(need, LEAD_HARDEST), self._lead_stops(w))

  def _lead_stops(self, w: World) -> float:
    """What it takes to stand behind a car that is stopping, if that goes on as it is"""
    now = max((-a for a in w.lead_accels), default=0.0)
    self.lead_brakes = [*self.lead_brakes[-4:], now] if w.leads else []
    brakes = float(np.median(self.lead_brakes)) if len(self.lead_brakes) == 5 else 0.0
    v = max(w.v + min(w.a, 0.0) * LEAD_LAG, 0.0)  # when the brakes have answered
    need = 0.0
    for distance, speed in w.leads:
      if speed >= w.v or (brakes < LEAD_BRAKES and speed > LEAD_STANDS):
        continue
      stands = distance + max(speed, 0.0) ** 2 / (2 * min(max(brakes, LEAD_BRAKES), LEAD_COUNTED))
      left = stands - LEAD_STOP_GAP - (w.v + v) / 2 * LEAD_LAG - w.spare * v
      need = max(need, min(v ** 2 / (2 * max(left, 1.0)), float(np.interp(w.v, *LEAD_END)) if w.v < LEAD_END[0][-1] else LEAD_STOP_HARDEST))
    return self._behind_later(w, need)

  def _behind_later(self, w: World, need: float) -> float:
    """What to brake with behind a car ahead, where braking evenly from here takes this much"""
    headway = w.leads[0][0] / max(w.v, 1.0) if w.leads else 0.0
    share = float(np.interp(w.v, *LEAD_LATER_ABOVE) * np.interp(self.known_for, *LEAD_LATER_KNOWN) * np.interp(headway, *LEAD_LATER_HEADWAY))
    return max(need - LEAD_LATER * max(LEAD_FIRM - need, 0.0) * share, 0.0)

  @staticmethod
  def _finishing(w: World, planned: float) -> bool:
    """Whether only the last bit of a stop behind a standing car is left. Not while the plan pulls up to it"""
    return bool(w.leads) and planned < 0.0 and w.v < FINISH_BELOW and w.leads[0][0] < FINISH_WITHIN and w.leads[0][1] < LEAD_STANDS / 5

  def _uncrowded(self, w: World, planned: float) -> float:
    """The plan, without pulling up to a car that is too close already"""
    near = LEAD_GAP + (w.follow + CROWD_ROOM) * w.v if w.v >= CROWD_ABOVE else 0.0
    crowded = [CROWD_CATCH * max(speed - w.v, 0.0) for distance, speed in w.leads if distance < near]
    last = planned if self.pull is None else self.pull
    if self.on.lead and crowded and min(crowded) < planned:
      self.pull = max(min(crowded), min(last, planned) - CROWD_JERK * self.dt)
    elif self.pull is not None:
      self.pull = last + CROWD_JERK * self.dt
    if self.pull is None or self.pull >= planned:
      self.pull = None
      return planned
    return self.pull

  def _lead_speed(self, said: float, v_ego: float, measured: bool = False) -> float:
    """The camera takes a car that is far away to be faster than it is. How fast the distance shrinks says so too, once there is enough of it.
    Halfway between the two, and never more than a jump of the camera to another car explains."""
    if len(self.lead_history) < LEAD_HISTORY or measured or (said >= v_ego and self.lead_history[-1][0] < LEAD_NEAR * v_ego):
      return said
    distance = np.array([d for d, _ in self.lead_history])
    if np.abs(np.diff(distance)).max() > max(0.12 * distance.max(), 3.0):
      return said
    slope = float(np.polyfit(np.arange(LEAD_HISTORY) * self.dt, distance, 1)[0])
    seen = float(np.mean([v for _, v in self.lead_history])) + slope
    return said + float(np.clip(seen - said, -6.0, 0.0)) / 2

  def _sign(self, w: World) -> tuple[float, float]:
    """Stops that the map knows, whether the model sees them or not: (for a stop sign or the end of the road, for a crossing that should have one)"""
    need = lift = 0.0
    self.sign = None
    for line in self._ahead(w):
      if line.kind != "stopSign":
        continue
      left = max(line.distance - SIGN_SHORT, 0.5)
      even = eased(w.v)[0] / max(left - SIGN_LAG * w.v, 0.5)
      if line.sure or line.ends or line.learned:
        even = even if line.sure else max(w.v ** 2 - END_SPEED ** 2, 0.0) / (2 * max(left, 5.0))
        if even > need and (even < SIGN_LATEST or self.demands["sign"].active):
          need, self.sign = even, line
      elif even > LIFT_START and left > 8.0 and w.v > END_SPEED:
        lift = LIFT
    return need, lift

  def _steadied(self, place: float) -> float:
    """The place of the stop, with a new one that the model sees. stop_at has moved on with the car already"""
    assert self.stop_at is not None
    off = place - self.stop_at
    if off >= 0.0:
      return self.stop_at + SIGN_STEADY * off
    return self.stop_at + (max(SIGN_STEADY * off, -SIGN_NEARER) if self.stop_at < SIGN_CLOSE else SIGN_FOLLOW * off)

  def _move_up(self, w: World) -> float | None:
    """The most acceleration on the way from behind a car that stood at a stop sign to its line, or None"""
    lead = w.leads[0] if w.leads else None
    if w.v < STANDING and not self.holding and self.moved and self.past_line <= 0.0 and lead is not None and lead[1] < 1.0:
      sign = min((line.distance for line in self._ahead(w) if line.kind == "stopSign" and line.sure), default=math.inf)
      place = min(sign - SIGN_SHORT, lead[0] + UP_PAST_LEAD)
      self.up_to = self.odometer + place if lead[0] - UP_OVER < sign < UP_WITHIN and place > UP_LEAST else None
    if self.up_to is None:
      return None
    left = self.up_to - self.odometer
    if w.v < STANDING and left < 1.0:  # there. With a car still close ahead that isn't the first row yet: it stands again, and ours moves up once more
      if lead is None or lead[0] > LEAD_NEAR_STOP:
        self.up_to, self.holding = None, True
      return -LAST_METERS
    soon = max(w.v + max(w.a, 0.0) * UP_LAG, 0.0)
    return max(min(UP_GAS, UP_GAIN * (math.sqrt(2 * UP_BRAKE * max(left - (soon - w.v) * UP_LAG, 0.0)) - soon) - UP_BRAKE), -HARDEST)

  def _bare_stop(self, w: World) -> bool:
    """Whether a stop is being made where the map has nothing, not even a sign that it only expects"""
    return self.stop_at is not None and self.stop_at < w.reach and not (self.by_sign or self.fixed) and \
           not any(abs(line.distance - self.stop_at) < MAP_NEAR for line in self._ahead(w))

  def _stay(self, w: World, slowest: float) -> None:
    """Keeps the place of a stop from moving away with a plan that only rolls, unless the map is sure of a sign. A sign that it only expects, as where the road
    ends, is no reason: there it happened"""
    self.full = self.full + 1 if slowest < ROLL_STANDS else 0
    if self.stop_at is None or self.by_sign or self.full >= STOP_FRAMES:
      self.nearest = None
      return
    if self.nearest is None and self.stop_at > ROLL_NEAR:
      return
    place = self.odometer + self.stop_at
    self.level = place if self.nearest is None else self.level + SIGN_STEADY * (place - self.level)
    self.nearest = self.level if self.nearest is None else min(self.nearest, self.level)
    self.stop_at = min(self.stop_at, max(self.nearest + (ROLL_AWAY_BARE if self._bare_stop(w) else ROLL_AWAY) - self.odometer, 0.0))

  def _behind_one_that_drives(self, w: World) -> bool:
    """Whether the car ahead drives on, and the map has no line between it and us"""
    if not w.leads or self.led_for < PULLS_AFTER:
      return False
    distance, speed = w.leads[0]
    return distance < PULLS_BEHIND and speed > PULLS_LEAD and not any(line.distance < distance for line in self._ahead(w))

  def _queue_at_a_line(self, w: World) -> bool:
    """Whether the car ahead stands before a stop sign or a light of the map, and there is none between it and us"""
    if not w.leads or w.leads[0][1] >= 1.0 or w.leads[0][0] > QUEUE_FAR:
      return False
    lines = [line.distance for line in self._ahead(w) if line.kind in ("stopSign", "signal")]
    return len(lines) > 0 and w.leads[0][0] < min(lines) < w.leads[0][0] + QUEUE_LINE
  def _in_queue(self, w: World) -> bool:
    """Whether it stands behind the car it came behind, and the map has no line between them"""
    if not w.leads or w.v >= STANDING or self.followed < FOLLOWED:
      return False
    distance, speed = w.leads[0]
    return distance < LEAD_QUEUE and speed < PULLS_LEAD and not any(line.distance < distance for line in self._ahead(w))

  def _stop(self, w: World, planned: float) -> float:
    """A stop that the model plans, or the map knows, made complete: once it is settled, the car stands before it goes on."""
    if self.holding:
      return LAST_METERS
    planned_speeds = np.maximum(w.speeds, 0.0)
    slowest = float(planned_speeds.min())
    where = float(w.x[int(planned_speeds.argmin())])
    if w.leads and planned < -HARDEST:
      # no stop at a line takes this much: the plan slows down for the car ahead. With 10 mph at the slowest that looked like a line, and behind highway
      # traffic that had braked hard and rolled on the car came to a stop
      self.marks.clear()
    waved = not self.by_sign and self._waved(w, where)
    if waved:
      self.marks.clear()
      self.stop_at, self.unmapped, self.fixed, self.stop_seen, self.roll_seen = None, False, False, 0, 0
    marked = self._marked(w, slowest, where) if not waved else None
    near = [speed for distance, speed in w.leads if distance < max(where, 0.0) + LEAD_NEAR_STOP]  # that is the other car's stop, not ours
    settled = self.stop_at is not None and (self.by_sign or self.unmapped)
    line = self.stop_at if settled else marked
    if line is not None:
      # unless it is over the line already: one that crosses the road, or has just gone, doesn't take the stop away. A car in the queue stands before the line
      standing = LEAD_OVER_LINE if settled else LEAD_NEAR_STOP
      near = [speed for distance, speed in w.leads if distance < line + (LEAD_LEAVING if speed > LEAD_LEAVES else standing)]
    if not near and (w.v < STANDING or self.led_for >= QUEUE_SEEN) and self._queue_at_a_line(w):
      near = [w.leads[0][1]]
    if near:
      self.lead_left = LEAD_LOST if min(near) < 1.0 else 0.0  # one that drives off is gone
    else:
      self.lead_left = max(self.lead_left - self.dt, 0.0)
    if self._in_queue(w):
      self.lead_left = LEAD_LOST
    behind = bool(near) or (self.lead_left > 0.0 and w.v < 2.0)
    drives = self._behind_one_that_drives(w)
    goes_on = planned > PULLS_STILL and not any(line.distance < PULLS_BEHIND for line in self._ahead(w))
    self.pulling = PULLS_FOR if drives and planned > PULLS_WITH and w.v < 2.0 else max(self.pulling - self.dt, 0.0) if goes_on else 0.0
    follows = self.stop_at is None and where < PULLS_OFF and (drives or self.pulling > 0.0)

    if behind or self.past_line > 0.0:
      self.stop_at, self.stop_seen, self.roll_seen, self.by_sign, self.unmapped, self.fixed = None, 0, 0, False, False, False
    else:
      sign = min((line.distance for line in self._ahead(w) if line.kind == "stopSign" and line.sure), default=math.inf)
      backed = {line.kind for line in self._ahead(w) if line.kind != "railroad" and abs(line.distance - where) < MAP_NEAR}
      bare = not backed and where < w.reach
      # a stop that the model makes by itself, such as at a red light that the map lacks, stays as it was
      rolls = (bare and slowest >= STOP_PLANNED_BARE and planned_speeds[-1] > slowest + STRAIGHT_ON and self._straight(w, where)
               and not self._in_bend(w, where))
      least = BARE_BEND_PLANNED if self.stop_at is None and w.v < GIVE_UP_SPEED and self._in_bend(w, where) else STOP_PLANNED_BARE
      low = STOP_PLANNED_MAP if "stopSign" in backed else LIGHT_PLANNED if "signal" in backed and not w.busy else \
            least if bare and not rolls else STOP_PLANNED
      stops = slowest < min(low, STOP_SLOWER * w.v) and (where < BACKED_WITHIN if backed else where < STOP_WITHIN and w.v < STOP_ENTRY)
      stops = stops and not follows and not waved
      self.stop_seen, self.roll_seen = (self.stop_seen + 1, self.roll_seen + rolls) if stops else (0, 0)
      # the model sees the line itself, the map only knows about where it is: near it, and if the model stands there, the model's place counts
      stands = self.stop_seen - self.roll_seen >= STOP_FRAMES
      placed = marked if marked is not None else self.stop_at if self.fixed else None
      if placed is not None and FIXED_MAP_OFF[0] < sign - placed < FIXED_MAP_OFF[1]:
        if marked is not None:
          self.stop_at = max(self._steadied(marked) if self.stop_at is not None and self.fixed else marked, 0.0)
        self.by_sign, self.unmapped, self.fixed = True, False, True
      elif stops and (self.stop_at is not None or stands or self.stop_seen >= (STRAIGHT_FRAMES if where > STRAIGHT_SOON else STOP_FRAMES)):
        place = max(where if slowest < STOP_PLANNED or abs(sign - where) >= MAP_NEAR else sign, 0.0)
        self.unmapped = bare and (not stands if self.stop_at is None else self.unmapped)
        if self.stop_at is not None and (self.unmapped or self._at_line(w, where)):
          place = self._steadied(place)
        self.stop_at = place
        self.by_sign = self.by_sign or abs(sign - where) < MAP_NEAR
      elif marked is not None and self.stop_at is None and ("stopSign" in backed or (bare and not self._in_bend(w, marked))):
        self.stop_at, self.unmapped, self.fixed = max(marked, 0.0), bare, True
        self.by_sign = abs(sign - marked) < MAP_NEAR
      elif marked is not None and self.fixed:
        self.stop_at = max(self._steadied(marked), 0.0)
      elif self._bare_stop(w) and bare and slowest < STOP_PLANNED and where > self.stop_at and not waved:
        self.stop_at = self._steadied(where)  # the plan only rolls by now, and it does so farther on
      elif self.demands["sign"].active and sign < STOP_WITHIN:
        # where the model has seen the line that stays the place: the map's, 2 m nearer from one frame to the next, braked with 2.2 m/s^2 just before standing
        if self.stop_at is None or abs(sign - self.stop_at) >= MAP_NEAR:
          self.stop_at = max(sign - SIGN_SHORT, 0.0)
        self.by_sign, self.unmapped = True, False
      at = self.stop_at
      if self.by_sign and at is not None and abs(sign - at) >= MAP_NEAR and any(line.green and abs(line.distance - at) < MAP_NEAR for line in w.lines):
        self.by_sign, self.stop_at = False, at if stops else None

    self._stay(w, slowest)
    if self.stop_at is not None:
      self.go_seen = self.go_seen + 1 if w.v > GIVE_UP_SPEED and slowest > min(GO_PLANNED, 0.8 * w.v) and not self.by_sign else 0
      straight = self._straight_there if self.fixed else self._straight
      self.bent = self.bent + 1 if self.unmapped and self.stop_at > BENT_AT_LEAST and not straight(w, where) else 0
      if self.go_seen >= GIVE_UP_FRAMES or self.bent >= BENT_FRAMES:
        self.stop_at, self.unmapped, self.fixed, self.bent, self.stop_seen, self.roll_seen = None, False, False, 0, 0, 0
        self.marks.clear()

    # standing in the first row counts as well, however it came to that, such as moving up after the car ahead has gone
    self.stood = self.stood + self.dt if w.v < STANDING and not behind and not follows and planned < 0.1 else 0.0
    if w.v < STANDING and self.moved and not behind and self.past_line <= 0.0 and (self.stop_at is not None or self.stood >= STOOD):
      self.holding = True
    if self.holding:
      return LAST_METERS
    if self.stop_at is None:
      self.firmly, self.rolled_on, self.known_from = False, False, 0.0
      return LAST_METERS if follows and self.pulling <= 0.0 and not behind and w.v < STANDING and 0.0 < planned <= PULLS_WITH else 0.0
    at_line = self.unmapped or self._at_line(w, self.stop_at)
    before = SIGN_LAG * w.v if self.by_sign else min(SIGN_BEFORE, SIGN_BEFORE_SHARE * self.stop_at) if at_line else 0.0
    before = max(before, SIGN_LAG * w.v, float(np.interp(self.stop_at, *SIGN_PAST))) if self.unmapped else before
    self.known_from = max(self.known_from, self.stop_at)
    on = self._roll_on(w)
    # still far from a sign and slow, ROLL_ON_LEAST ends it meters before the place. At 0000000c 7:19 a car 39 m ahead had taken this back in time
    crawls = not self.to_paint and bool(w.leads) and self.stop_at > LAST_DISTANCE and w.v ** 2 / (2 * self.stop_at) < ROLL_ON_LEAST
    if on is not None and not crawls:
      self.rolled_on = True
      far, share = eased(w.v)
      ends = on - w.v ** 2 / (2 * LAST_METERS) < ROLL_IN_SHORT
      least = LAST_METERS if on < 0.15 else float(np.interp(w.v, *ROLL_IN)) if ends else ROLL_ON_LEAST
      need = max(share * far / max(on - SIGN_LAG * w.v, 0.3), least)
      need += self.roll_short * float(np.interp(w.v, *ROLL_SHORT_SPEEDS))
      return min(need, float(np.interp(w.v, *ROLL_END)) if w.v < ROLL_END[0][-1] else HARDEST)
    even = w.v ** 2 / (2 * max(self.stop_at - before, 0.5))
    if at_line:
      far, share = eased(w.v)
      even = far / max(self.stop_at - before, 0.5)
      self.firmly = even > self._firm(w) * FIRMLY_UNTIL if self.firmly else even > self._firm(w) - FIRMLY_FROM
      even = share * self._later(w, even)
      even += self.short * float(np.interp(w.v, *SHORT_SPEEDS)) if self.firmly else 0.0
    # far from the line this is the same even braking as for any slowdown. The last meters are where a rolling stop is made a full one
    last = self.stop_at < 1.0 or (w.v < 2.0 and self.stop_at < LAST_DISTANCE)
    if even <= EVEN_KEEP and w.v >= 4.0:
      return 0.0
    if at_line and w.v < SIGN_END[0][-1]:
      even = min(even, float(np.interp(w.v, *SIGN_END)), float(np.interp(w.v + min(w.a, 0.0) * SIGN_END_LAG, *SIGN_END_SOON)))
    # past that place, and still rolling, what the brakes give less counts as before
    more = self.roll_short * float(np.interp(w.v, *ROLL_SHORT_SPEEDS)) if last and self.rolled_on else 0.0
    return min(max(even, LAST_METERS + more if last else 0.0), HARDEST)

  # *** what the planner uses ***

  def cap(self, w: World, planned: float) -> float:
    """The acceleration to ask for, never more than planned."""
    self.gas_for = 0.0
    out = self._cap(w, planned)
    self.last = -out
    return out

  def _cap(self, w: World, planned: float) -> float:
    self.moved = self.moved or w.v > 1.0
    self._drive_on(w.v)
    ahead = w.leads[0][0] if w.leads else math.inf
    self.led_for = self.led_for + self.dt if w.leads and abs(ahead - self.led_at) < PULLS_JUMP else 0.0
    self.known_for = self.known_for + self.dt if w.leads and abs(ahead - self.led_at) < max(PULLS_JUMP, LEAD_SAME * ahead) else 0.0
    self.led_at = ahead
    gone = self.followed >= FOLLOWED and bool(w.leads) and min(w.leads)[1] > FLOOR_LEFT_DRIVES
    self.left = FLOOR_LEFT if gone else 0.0 if w.leads else max(self.left - self.dt, 0.0)
    if w.v >= STANDING:
      self.followed = min(self.followed + self.dt, PULLS_AFTER) if w.leads else max(self.followed - self.dt, 0.0)
    if planned > 0.0:
      planned = self._uncrowded(w, planned)
      planned = self._easy_gas(w, planned) if self.on.curve else planned
      if self.go_gently > 0.0 and w.v < GO_GENTLY_BELOW:
        planned = min(planned, GO_GENTLY)
      self.tapped = self.tapped and self.stop_at is not None and not self.holding
      if self.tapped:
        planned *= float(np.interp(w.v ** 2 / (2 * max(self.stop_at, 0.5)), TAP_NO_GAS, (1.0, 0.0)))
    else:
      self.pull = self.gas = None

    far = bool(w.leads) and all(distance > LEAD_FAR * w.v and speed < LEAD_FAR_STANDS for distance, speed in w.leads) and not w.slippery
    self.demands["lead"].start = float(np.interp(w.v, *LEAD_START_FAR)) if far else LEAD_START
    self.asked["even"] = min(self.demands["even"].update(self._even(w) if self.on.even else 0.0), HARDEST)
    self.asked["curve"] = self.demands["curve"].update(self._curve(w) if self.on.curve else 0.0)
    self.asked["lead"] = self.demands["lead"].update(self._lead(w) if self.on.lead else 0.0)
    if self.on.lead and self._finishing(w, planned):
      self.asked["lead"] = max(self.asked["lead"], FINISH)
    if any(line.kind == "signal" and abs(line.distance) < 2.0 and w.green(line.distance) for line in w.lines):
      self.green_at = self.odometer
    self._feel(w)
    self.demands["sign"].start = self._firm(w) - SIGN_SOON
    up = self._move_up(w) if self.on.stop else None
    if up is not None:
      planned = min(planned, up)
      self.stop_at, self.stop_seen, self.roll_seen, self.by_sign, self.unmapped, self.fixed = None, 0, 0, False, False, False
      self.stood = 0.0
      self.marks.clear()
    sign, lift = self._sign(w) if self.on.stop else (0.0, 0.0)
    self.asked["sign"] = min(self.demands["sign"].update(sign), HARDEST)
    self.asked["junction"] = self.demands["junction"].update(lift)
    self.asked["stop"] = max(-up, 0.0) if up is not None and not self.holding else self._stop(w, planned) if self.on.stop else 0.0
    if self.stop_at is not None and self.by_sign:
      self.asked["sign"] = 0.0  # the stop has it now, and may know the line better
    if self.stands_at is not None and self.stands_at >= 0.0 and self.stop_at is not None:
      self.asked["even"] = 0.0  # that is for the model's place, before the line

    reason = max(self.asked, key=lambda name: self.asked[name])
    wanted = -self.asked[reason] if self.asked[reason] > 0.0 else None
    if wanted is None and self.out is None:
      self.reason = "nothing"
      return planned
    # from the plan on, or from where it was. A plan that already brakes for more takes this along, but only as far as this wants to go itself:
    # braking harder than that ends when the plan's does
    goal = wanted if wanted is not None else planned + 1.0
    last = max(min(planned, 0.0), -HARDEST) if self.out is None else min(self.out, max(planned + JERK_ON * self.dt, goal))
    self.out = float(np.clip(goal, last - JERK_ON * self.dt, last + JERK_OFF * self.dt))
    if self.holding:
      self.out = min(self.out, -0.3)
    if wanted is None and self.out >= planned:
      self.out = None
      self.reason = "nothing"
      return planned
    self.reason = reason if self.out < planned and wanted is not None else "nothing"
    return min(planned, self.out)

  @property
  def hold(self) -> bool:
    return self.holding

  def _from_here(self, w: World) -> float:
    """The fastest from which everything that the map knows ahead can still be reached gently"""
    speeds = [math.inf]
    speeds += [math.sqrt(EASE_LATERAL * bend.radius + 2 * EASE_BEND * max(bend.start - LINE_BEFORE, 0.0)) for bend in w.bends if bend.end > 0.0]
    speeds += [math.sqrt(2 * EASE_LINE * max(line.distance - LINE_BEFORE, 0.0)) for line in self._ahead(w)]
    return min(speeds)

  def calm(self, w: World) -> float | None:
    """The least that the model may ask for while it brakes lightly for nothing that anything else knows of, or None"""
    need, where, planned = self._planned(w)
    if (not self.on.calm or w.a_model > CALM_LIFT or w.v < CALM_SPEED or where > w.reach or self.stop_at is not None or self.holding
        or self._explained(w, where, planned) or float(self._curve_speeds(w).min()) < w.v + CURVE_MARGIN):
      self.questioned = max(self.questioned - self.dt, 0.0)
      return None
    self.questioned = min(self.questioned + self.dt, CALM_FOR[1])
    meant = max(np.interp(self.questioned, CALM_FOR, (0.0, 1.0)), np.interp(w.a_model, CALM_MODEL, (1.0, 0.0)), np.interp(need, CALM_NEED, (0.0, 1.0)))
    return float(CALM_LIFT + meant * (w.a_model - CALM_LIFT))

  def wait(self, w: World) -> float | None:
    """The least that the model may ask for on the way to a stop sign, on the map or not, or None. Runs after cap() of the frame before, which settled where"""
    at = self.stop_at
    if (not self.on.stop or at is None or self.holding or w.a_model >= 0.0 or (w.leads and (self.stands_at or -1.0) < 0.0)
        or not (self.unmapped or self.to_paint or self._at_line(w, at))
        or (float(self._curve_speeds(w).min()) < w.v + CURVE_MARGIN and at > 10.0)):
      self.waits = None
      return None
    if self.stands_at is not None and self.stands_at >= 0.0:
      # from what the stop takes: what was asked for last holds the model's own braking, which is for a place up to 2.5 m nearer
      least = -max(self.asked["stop"], ROLL_ON_LEAST)
      place = min(ROLL_ON_PLACE[0] * w.v ** 2 / (2 * max(at, 0.3)), ROLL_ON_PLACE[1]) if w.hint < FLOOR_HINT or not self.to_paint else 0.0
      own = max(place + ROLL_ON_MODEL[1], 0.0)
      least = float(least + np.interp(w.a_model + own, ROLL_ON_MODEL, (1.0, 0.0)) * min(w.a_model - least, 0.0))
      self.waits = min(least, (w.a_model if self.waits is None else self.waits) + (WAIT_JERK if self.to_paint else ROLL_ON_JERK) * self.dt)
      return self.waits
    even = w.v ** 2 / (2 * max(at - max(SIGN_LAG * w.v, min(SIGN_BEFORE, SIGN_BEFORE_SHARE * at)), 0.5))
    if self._planned(w)[0] > WAIT_NEED * even:
      self.waits = None
      return None
    far, share = eased(w.v)
    least = -share * self._later(w, far * even * 2 / max(w.v ** 2, 0.1))
    least = min(least, float(np.interp(even / self._firm(w), *WAIT_GIVES)) * w.a_model)
    least = float(least + np.interp(w.a_model, WAIT_MODEL, (1.0, 0.0)) * min(w.a_model - least, 0.0))
    self.waits = min(least, (w.a_model if self.waits is None else self.waits) + WAIT_JERK * self.dt)
    return self.waits

  def floor(self, w: World) -> float | None:
    """The least that the model may ask for on clear road, or None. Runs after cap() of the frame before: a reason there keeps it off."""
    if not self.on.floor:
      return None
    curve = float(self._curve_speeds(w, 0.2).min())
    from_here = self._from_here(w)
    target = min(w.v_set, curve, w.limit + OVER_LIMIT if w.limit > 0.0 else math.inf)
    planned = np.maximum(w.speeds, 0.0)
    self.feels += (w.a_model - self.feels) * self.dt / 1.0
    far, left = min(target, from_here) - w.v >= FLOOR_FAR, self.left > 0.0 and not w.leads
    slowest = (FLOOR_LEFT_SLOW if left else FLOOR_SLOW) if far else FLOOR_SPEED
    reasons = (
      w.v < slowest, w.reach < FLOOR_REACH * w.v, w.busy, any(distance < FLOOR_LEAD * w.v or speed < w.v for distance, speed in w.leads),
      w.hint > FLOOR_HINT and not w.leads,
      w.turn < FLOOR_TURN, from_here < w.v,
      self.out is not None, self.stop_at is not None, self.holding, w.a_model < FLOOR_MODEL, bool(planned.min() < FLOOR_PLAN * w.v),
      not math.isfinite(w.v_set))
    if any(reasons):
      self.clear_for = self.push = 0.0
      now = w.busy or reasons[3] or w.turn < FLOOR_TURN or self.out is not None or self.stop_at is not None or self.holding or w.a_model < FLOOR_MODEL
      return self._ease_push(w, 0.0, now=now)
    self.clear_for += self.dt
    missing = min(target, from_here) - w.v
    most = np.interp(missing, *FLOOR_PUSH) + np.interp(missing, *FLOOR_MORE) * np.interp(w.v, *FLOOR_MORE_AT)
    feels = min(self.feels, w.a_model)
    closer = float(np.interp(feels, FLOOR_TOUCH, (0.0, 1.0)))
    wanted = float(np.clip(FLOOR_GAIN * (missing - np.interp(closer, (0.0, 1.0), (FLOOR_ENOUGH, FLOOR_CLOSER[0]))), 0.0, most))
    if self.clear_for < FLOOR_CLEAR:
      return self._ease_push(w, 0.0)
    jerk = FLOOR_LEFT_JERK if far and left else FLOOR_JERK
    self.push = float(np.clip(wanted, self.push - 2 * FLOOR_JERK * self.dt, self.push + jerk * self.dt))
    sideways = float(np.abs(w.yaw_rates * w.speeds)[T <= FLOOR_BEND_SOON].max())
    share = max(np.interp(feels, FLOOR_FADE, (0.0, 1.0)) * np.interp(missing, (FLOOR_ENOUGH, FLOOR_ALL), (0.0, 1.0)),
                closer * np.interp(missing, FLOOR_CLOSER, (0.0, 1.0)))
    share = float(share * np.interp(sideways, FLOOR_BEND, (1.0, 0.0)))
    return self._ease_push(w, max(share * (self.push - w.a_model), 0.0), jerk)

  def _ease_push(self, w: World, wanted: float, jerk: float = FLOOR_JERK, now: bool = False) -> float | None:
    """0x3a 8:23: a plan a little slower than before took 0.5 m/s^2 of gas away in one frame. It may come and go only gently"""
    self.added = 0.0 if now else float(np.clip(wanted, self.added - 2 * FLOOR_JERK * self.dt, self.added + jerk * self.dt))
    return w.a_model + self.added if self.added > 0.0 else None


NO_MAP: tuple = ((), (), 0.0, 0.0)  # lines, bends, reach, limit
SERVICES = ['whiskersMapInfo', 'navInstruction', 'whiskersRoadSigns', 'whiskersCarState']  # what plannerd receives for it, and may go without


class PlannerApproach:
  """Approach with real messages, for longitudinal_planner.py. If it fails, it is left out for the rest of the drive.
  Only for Hyundai with openpilot's gas and brake, as Smoother Stops: it was made and measured on the operator's Sonata."""

  def __init__(self, CP, dt: float, params: Params | None = None):
    settings = Settings.read(params if params is not None else Params())
    self.settings = settings
    self.modes = driving_mode.Modes.create(CP, params if params is not None else Params())
    ours = CP.brand == "hyundai" and CP.openpilotLongitudinalControl
    self.rule: Approach | None = Approach(settings, dt) if settings.any and ours else None
    self.dt = dt
    self.world: World | None = None
    self.map_age = math.inf
    self.driven = 0.0                 # m since the map's last message
    self.map: tuple[tuple[Line, ...], tuple[Bend, ...], float, float] = NO_MAP
    self.lights = SeenLights()
    self.line = SeenLine()
    self.braking = SourcesBraking(dt, late=not ours or has_camera_objects(CP))
    self.weather = Slippery(dt)       # wipers on and near freezing
    self.gripped = 0.0                # s in a row that the car slows down with PROVEN
    self.proven_for = 0.0             # s that this still counts as the road's grip

  @property
  def enabled(self) -> bool:
    return self.rule is not None

  @property
  def slippery(self) -> bool:
    """Wipers on and near freezing, as of the last plan"""
    return self.world is not None and self.world.slippery

  @property
  def lead_room(self) -> float:
    """s more for the lead planner"""
    return LEAD_ROOM if self.rule is not None and self.settings.lead else 0.0

  def lead_braking(self, sm) -> Seen:
    """How the car ahead brakes by its speed, for the lead planner, which only knows what the camera reports"""
    if self.rule is None or not self.settings.lead:
      return NOTHING
    try:
      return self.braking.update(sm['radarState'].leadOne, sm['modelV2'], sm['carState'].vEgo)
    except Exception:
      self._failed()
      return NOTHING

  @property
  def hold(self) -> bool:
    return self.rule is not None and self.rule.hold

  @property
  def stops(self) -> tuple[float, ...]:
    return self.rule.stops if self.rule is not None else ()

  @property
  def expects(self) -> float | None:
    return self.rule.expects if self.rule is not None else None

  @property
  def stands(self) -> float | None:
    return self.rule.stands if self.rule is not None else None

  def _failed(self) -> None:
    cloudlog.exception("the approach rule failed, and is off for this drive")
    self.rule = None

  def reset(self, sm) -> None:
    if self.rule is None:
      return
    try:
      CS = sm['carState']
      self.rule.reset(CS.vEgo, CS.gasPressed, self._map(sm, CS.vEgo)[0])
    except Exception:
      self._failed()

  def _map(self, sm, v: float) -> tuple:
    """(lines, bends, reach, limit), counted down from the map's last message"""
    self.map_age += self.dt
    self.driven += max(v, 0.0) * self.dt
    # a message that says it doesn't know, as after a bad GPS fix, takes nothing back: a sign that was 60 m ahead is still there
    if 'whiskersMapInfo' in getattr(sm, 'data', {}) and sm.updated['whiskersMapInfo'] and sm.valid['whiskersMapInfo']:
      info = sm['whiskersMapInfo']
      self.map_age, self.driven = 0.0, 0.0
      self.map = (tuple(Line(s.distance, str(s.kind), s.facesUs, s.roadEnds, s.basis == 'learned') for s in info.stops if math.isfinite(s.distance)),
                  tuple(Bend(c.start, c.end, c.radius) for c in info.curves if math.isfinite(c.start + c.end + c.radius)), info.reach, info.speedLimit)
    if self.map_age > MAP_STALE:
      braking = self.rule is not None and self.rule.demands["sign"].active and self.rule.sign is not None and self.map_age <= MAP_SIGN_STALE
      at = self.rule.sign.distance if braking else math.inf
      # both a frame apart at most: this very sign, and nothing else of the map
      self.map = (tuple(line for line in self.map[0] if line.sure and abs(line.distance - self.driven - at) < SIGN_SAME), *NO_MAP[1:])
    self.lights.update(sm, v, self.dt)
    self.line.update(sm, v, self.dt)
    lines, bends, reach, limit = self.map
    d = self.driven
    return (tuple(self._seen(replace(line, distance=line.distance - d)) for line in lines),
            tuple(replace(bend, start=bend.start - d, end=bend.end - d) for bend in bends), max(reach - d, 0.0), limit)

  def _seen(self, line: Line) -> Line:
    """A learned stop is a light like those on the map once the camera has seen it green. Where the road ends the car still has to turn"""
    if not line.learned or not self.lights.go(line.distance):
      return line
    return replace(line, kind="stopSign" if line.ends else "signal", sure=False, learned=False, green=True)

  def _look(self, sm, v_set: float, follow: float, closer: float = 0.0) -> World:
    CS, model, radar = sm['carState'], sm['modelV2'], sm['radarState']
    v = CS.vEgo
    lines, bends, reach, limit = self._map(sm, v)
    x, speeds, yaw_rates = v * T, np.full(len(T), v), np.zeros(len(T))  # without a plan only the car ahead counts
    if len(model.position.x) == len(model.velocity.x) == len(model.orientationRate.z) == len(T):
      plan = np.array([model.position.x, model.velocity.x, model.orientationRate.z])
      if np.isfinite(plan).all():
        x, speeds, yaw_rates = plan
    turn = math.inf
    if 'navInstruction' in getattr(sm, 'data', {}) and sm.alive['navInstruction'] and sm.valid['navInstruction']:
      turn = sm['navInstruction'].maneuverDistance
    stopping = self.modes.stopping(sm['selfdriveState'].personality)
    measured = radar.leadOne.present and radar.leadOne.radar
    # the reserve for a stop behind a car is part of the gap that Closer at Low Speed shortens: with all of it every such stop began with a jab
    spare = max(stopping.spare - closer, min(stopping.spare, SPARE_CLOSER)) if measured else stopping.spare
    slippery = self.weather.update(sm)
    if 'whiskersCarState' in getattr(sm, 'data', {}) and sm.alive['whiskersCarState']:
      state = sm['whiskersCarState']
      freezing = state.outsideTempValid and state.outsideTemp <= FREEZING
    else:
      freezing = False
    self.gripped = self.gripped + self.dt if v > GRIP_ABOVE and PROVEN[0] <= -CS.aEgo <= PROVEN[1] else 0.0
    self.proven_for = PROVEN_FOR if self.gripped >= PROVEN_TIME else max(self.proven_for - self.dt, 0.0)
    if self.rule is not None:
      self.rule.grips(self.gripped >= PROVEN_TIME)
    gentle = driving_mode.STOPPING[0].firm if slippery else UNPROVEN if freezing and self.proven_for <= 0.0 else math.inf
    return World(
      v=v, a_model=model.action.desiredAcceleration, v_set=v_set, x=x, speeds=speeds, yaw_rates=yaw_rates, roll=sm['vehicleParameters'].roll,
      leads=tuple((lead.dRel, lead.vLead) for lead in (radar.leadOne, radar.leadTwo) if lead.present),
      measured=measured,
      lead_accels=tuple(lead.aLeadK for lead in (radar.leadOne, radar.leadTwo) if lead.present), a=CS.aEgo,
      hint=model.leadsV3[0].prob if len(model.leadsV3) else 0.0, follow=follow,
      busy=CS.leftBlinker or CS.rightBlinker or CS.steeringPressed or CS.gasPressed or str(model.meta.laneChangeState) != 'off',
      turn=turn, lines=lines, bends=bends, reach=reach, limit=limit, firm=min(stopping.firm, gentle), spare=spare,
      slippery=slippery, green=self.lights.clear, red=self.lights.stops, farther=self.line.farther, to_light=self.line.to_light)

  def floor(self, sm, v_set: float, follow: float, a_model: float, eased: bool, closer: float = 0.0) -> float:
    """The model's request, raised on clear road. Comes first in a frame.
    eased: the planner has lowered it for a sharp curve or for the steering's limit, which must not be undone here. closer: s that close_follow.py
    has taken out of follow"""
    if self.rule is None:
      return a_model
    try:
      self.world = self._look(sm, v_set, follow, closer)
      self.world.busy = self.world.busy or eased
      least = [least for least in (self.rule.floor(self.world), self.rule.calm(self.world), self.rule.wait(self.world)) if least is not None]
      return max([a_model, *least])
    except Exception:
      self._failed()
      return a_model

  @property
  def coast(self) -> float:
    """What the planner makes of 1 m/s too fast for the set speed, in m/s^2"""
    return COAST if self.rule is not None and self.settings.coast else 1.0

  def cap(self, planned: float) -> float:
    if self.rule is None or self.world is None:
      return planned
    try:
      return self.rule.cap(self.world, planned)
    except Exception:
      self._failed()
      return planned

  def fill(self, message) -> None:
    """Into whiskersSpeedPlan.approach"""
    rule = self.rule
    if rule is None:
      return
    message.reason, message.holding, message.push = rule.reason, rule.holding, rule.push
    message.stopping, message.stopDistance = rule.stop_at is not None, rule.stop_at or 0.0
    message.even, message.curve, message.lead, message.stop = (rule.asked[name] for name in ("even", "curve", "lead", "stop"))
    message.sign, message.junction = rule.asked["sign"], rule.asked["junction"]
    message.signDistance = rule.sign.distance if rule.sign is not None else 0.0
    message.curveSpeed = rule.curve_speed
