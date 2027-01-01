using Cxx = import "/include/c++.capnp";
$Cxx.namespace("cereal");

@0xb526ba661d550a59;

# custom.capnp: a home for empty structs reserved for custom forks
# These structs are guaranteed to remain reserved and empty in mainline
# cereal, so use these if you want custom events in your fork.

# DO rename the structs
# DON'T change the identifier (e.g. @0x81c2f05a394cf4af)

# WhiskersPilot: which driving model is running and whether it is actually route-conditioned.
struct WhiskersModelState @0x81c2f05a394cf4af {
  activeModel @0 :Text;          # "stock" | "knav"
  requestedMode @1 :Text;        # WhiskersDrivingModel param: "auto" | "stock" | "knav"
  knavAvailable @2 :Bool;        # the k-model is compiled and loaded
  knavError @3 :Text;            # why the k-model is unavailable, if it is
  routeConditioned @4 :Bool;     # k-model active and fed a valid map frame and route instruction
  navMapValid @5 :Bool;          # a fresh, valid mapsd frame is being fed
  navInstructionValid @6 :Bool;  # a valid navInstruction is being fed
  pendingModel @7 :Text;         # model to switch to at the next disengaged moment, "" if none
  navOdinType @8 :Int8;          # Valhalla Odin maneuver id fed to the model, -1 if none
  navDistanceInput @9 :Float32;  # the scaled distance fed to the model
  switchCount @10 :UInt16;       # model switches this drive
}

# WhiskersPilot: what the route says about lanes and turns, from navd once a second.
struct WhiskersNavState @0xaedffd8f31e7b55d {
  motorway @0 :Bool;             # the car is on a motorway: every lane goes its way
  laneGuides @1 :List(LaneGuide);  # nearest first
  turns @2 :List(Turn);          # that need a good part of the steering wheel, nearest first. Estimated from the map's lines
  steeringAngleLimit @3 :Float32;  # degrees at the steering wheel, above which a turn is tight. 0 when the warning is off
  offRoute @4 :Bool;             # the car is away from the route's line: no directions are said until there is a new route
  roundaboutExit @5 :UInt8;      # which exit the next maneuver takes, if it is a roundabout; 0 if it isn't known

  struct LaneGuide {
    distance @0 :Float32;        # meters ahead along the route
    valid @1 :List(Bool);        # left to right, the lanes going the car's way: whether each stays on the route
  }

  struct Turn {
    start @0 :Float32;           # meters ahead along the route, negative once the car is in it
    end @1 :Float32;
    radius @2 :Float32;          # meters, where it is tightest
    heading @3 :Float32;         # degrees the road turns by, to the right positive
    steeringAngle @4 :Float32;   # degrees at the steering wheel
    tight @5 :Bool;              # more than the limit: the car may not make it by itself
  }
}

# WhiskersPilot: lane changes without a nudge and for the route, from modeld with every frame while one of them is on.
struct WhiskersLaneChange @0xf35cc4560bbf6ec2 {
  routeRequest @0 :Side;         # the route needs a lane change this way
  signalRequest @1 :Side;        # openpilot wants this turn signal on, where the car lets it
  signalPrompt @2 :Side;         # the driver is asked to put this turn signal on
  forTurn @3 :Bool;              # signalRequest or signalPrompt is for a turn, not a lane change
  armed @4 :Bool;                # the pending lane change will start by itself, without a nudge
  waitingFor @5 :Waiting;        # what holds a lane change that would otherwise start by itself
  assisted @6 :Bool;             # the lane change under way was started without a nudge
  lanesLeft @7 :Int8;            # lanes seen on each side of the car's, at least; -1 if unknown
  lanesRight @8 :Int8;
  turnOurs @9 :Bool;             # the driver's signal is for a turn of the route that WhiskersPilot is going to make
  turnWaits @10 :Bool;           # and it makes it once the driver presses the gas: there is a sign or a light
  turnFinish @11 :Bool;          # the driver has begun a turn of the route, and the driving model plans the rest of it

  enum Side {
    none @0;
    left @1;
    right @2;
  }

  enum Waiting {
    nothing @0;
    blindSpotSensors @1;         # the car has none that openpilot can read
    blindSpot @2;                # a car is there
    lane @3;                     # no lane to be seen on that side
    speed @4;
    slowing @5;
    exit @6;                     # the outer lane leaves the route at an exit before ours
    turn @7;                     # the signal is for the route's next turn
    oncoming @8;                 # the lane may be for oncoming traffic: the map doesn't show a one-way road
  }
}

# WhiskersPilot: what the car reports that carState leaves out, from card.
struct WhiskersCarState @0xda96579883444c35 {
  blindSpotsWatched @0 :Bool;    # the blind spot sensors are on and working, so no warning means an empty blind spot
  wipers @1 :Wipers;
  headlights @2 :Lights;
  outsideTempValid @3 :Bool;
  outsideTemp @4 :Float32;       # degrees Celsius
  tirePressures @5 :List(Float32);  # kPa: front left, front right, rear left, rear right. Empty if the car doesn't say
  tireLow @6 :List(Bool);        # the car's own warning, in the same order. Empty if the car doesn't say
  dashSpeedLimit @7 :Float32;    # m/s, from the car's own navigation. 0 if there is none
  lightSwitch @8 :LightSwitch;
  darkOutside @9 :Bool;          # the car's own light sensor. Also in the rain by day. False too if the car doesn't say
  setSpeedOffer @10 :Float32;    # km/h like carState.vCruise: what one press of the set speed button takes, for a new speed limit. 0 if nothing
  setSpeedByLimit @11 :Bool;     # the set speed has just changed by itself for a new speed limit
  angleSteeringDropped @12 :Bool;  # the power steering has just stopped steering by angle, torque takes over: the driver has to help
  steersByAngle @13 :Bool;       # the power steering steers by angle, or is about to, spas_steering.py
  angleOffPath @14 :Bool;        # it does, but the wheel can't be where the path wants it, in a tight corner or out of one: the driver has to steer
  wheelStraightens @15 :Bool;    # the parked car turns its wheel to the middle by itself, straighten_wheel.py
  steersByTorque @16 :Bool;      # the power steering says that it takes the usual torque, or did since the last message. Only with angle steering
  angleSteering @17 :AngleSteering;  # whether the driver can count on it in a tight turn, spas_steering.py
  angleSteeringAgainIn @18 :UInt16;  # s until it is asked again, while it waits. 0: as soon as the road allows it
  angleSteeringWhy @19 :NoAngle;  # why it doesn't steer by angle now, for the driving screen

  enum NoAngle {
    none @0;                     # it does, or openpilot doesn't steer at all, or it is off for the drive
    retries @1;                  # the power steering has let go, and is asked again at once or after angleSteeringAgainIn
    bend @2;                     # it begins on a straight road only
    hand @3;                     # the driver's hand is on the wheel, or was a moment ago
    speed @4;                    # faster than the power steering holds an angle
  }

  enum AngleSteering {
    unknown @0;                  # switched off, or a car without it
    ready @1;
    waits @2;                    # the power steering has let go, and is asked again later
    offFault @3;                 # the rest: not in this drive any more
    offDropouts @4;
    offRefused @5;
    offError @6;
  }
  sweepTitle @20 :Text;          # what the screen says during the lock sweep test, spas_sweep_test.py. Empty without it
  sweepText @21 :Text;
  sweepUrgent @22 :Bool;         # the parked car's wheel turns by itself, or is about to, spas_parked_test.py

  enum LightSwitch {
    unknown @0;
    off @1;
    parking @2;
    low @3;
    auto @4;
  }

  enum Wipers {
    unknown @0;
    off @1;
    intermittent @2;
    low @3;
    high @4;
  }

  enum Lights {
    unknown @0;
    off @1;
    on @2;                       # low or high beams: it is dark, or somebody thinks so
  }
}

# WhiskersPilot: the road the car is on, from the map, from roadd. Not valid without a map or a good GPS fix.
struct WhiskersRoad @0x80ae746ee2596b11 {
  oneWay @0 :Bool;               # every road the car can be on here goes one way, so no lane is for oncoming traffic
}

# WhiskersPilot: how this drive is being driven and on what, from researchd, once a second and in every mode. Its JSON copy is kept next to
# the drives, see whiskers/drive_records.py. New fields go at the end; everything in Mode counts as a change of mode.
struct WhiskersDriveMode @0xa5cd762cd951a455 {
  drive @0 :Text;                      # its name: the folders of its minutes are <drive>--0, <drive>--1 and so on
  modeChanges @1 :UInt16;              # since the drive began. 0: one mode from start to end
  mode @2 :Mode;
  state @3 :State;

  struct Mode {
    preset @0 :Text;                   # the research preset, "" for none. The rest says what was really set
    openpilotLongitudinal @1 :Bool;    # WhiskersPilot has the gas and brake. Otherwise they are the car's own cruise control's
    openpilotLongitudinalWanted @2 :Bool;  # the setting
    driverMonitoring @3 :Bool;
    shadowDriverMonitoring @4 :Bool;   # off, but what it would have done is logged
    alwaysOnDriverMonitoring @5 :Bool;
    commaServers @6 :Bool;             # may be connected to right now
    commaServersWanted @7 :Bool;       # the setting
    commaWithoutDriverMonitoringDEPRECATED @8 :Bool;
    drivingModel @9 :Text;             # the setting: auto, stock or knav
    strongBraking @10 :Bool;
    autoLaneChange @11 :Bool;
    routeLaneChange @12 :Bool;
    turnSignals @13 :Bool;
    navigation @14 :Bool;
    personality @15 :Text;
    openpilotEnabled @16 :Bool;
    radarOnCameraSide @17 :Bool;
    maneuver @18 :Text;                # "", longitudinal, lateral or joystick
    recordCabin @19 :Bool;             # the cabin camera's video
    recordAudio @20 :Bool;
    tightTurnAngle @21 :UInt16;        # degrees at the steering wheel above which turns are announced, 0 for never
    features @22 :Text;                # everything in whiskers/features.py, as JSON
    commaUses @23 :Text;               # what comma's servers may be used for right now: names of settings, with spaces between
  }

  struct State {
    forkVersion @0 :Text;
    openpilotVersion @1 :Text;
    osVersion @2 :Text;
    commit @3 :Text;
    branch @4 :Text;
    dirty @5 :Bool;                    # changed since that commit
    car @6 :Text;
    pandaType @7 :Text;
    harness @8 :Text;
    safetyModel @9 :Text;
    safetyParam @10 :UInt16;
    alternativeExperience @11 :Int16;
    pandaFaults @12 :List(Text);
    radarKept @13 :Bool;               # WhiskersPilot has the gas and brake, and the car's radar stays on next to it
    factoryAeb @14 :FactoryAeb;
    calibration @15 :Text;
    calibrationPercent @16 :Int8;
    calibrationRpy @17 :List(Float32);
    activeModel @18 :Text;             # the model that drives: stock or knav
    routeFollowed @19 :Bool;           # by that model
    destinationSet @20 :Bool;
    clockSet @21 :Bool;                # the device knows the time of day
  }

  enum FactoryAeb {
    unknown @0;                        # not a car whose messages are understood, or not known yet
    on @1;                             # as far as the messages show
    off @2;                            # the car says so, for example by its own setting
    fault @3;                          # the radar or the brakes report one
    silent @4;                         # nothing from the radar, as when WhiskersPilot has turned it off
  }
}

# WhiskersPilot: the car's own emergency braking (AEB), as it is on the bus, from researchd. The raw messages are in "can", of which the short
# log has next to nothing. Flags and warnings hold since the last message, so none is too short to be seen.
struct WhiskersFactoryAeb @0xf98d843bfd7004a3 {
  state @0 :WhiskersDriveMode.FactoryAeb;
  status @1 :UInt8;                    # FCA11 FCA_Status: 1 off, 2 on
  failInfo @2 :UInt8;                  # FCA11 FCA_Failinfo: 0 is no fault
  driverSetting @3 :UInt8;             # FCA11 FCA_DrvSetStatus
  warning @4 :UInt8;                   # FCA11 CF_VSM_Warn
  braking @5 :Bool;                    # FCA11 asks the brakes for it
  deceleration @6 :Float32;            # m/s^2, what it asks for
  acknowledged @7 :Bool;               # TCS13 FCA_ACK: the brakes say they do it
  brakesState @8 :UInt8;               # TCS13 ACCEnable: 0 ready, 1 to 3 faults
  equipped @9 :Bool;                   # TCS13 AEB_EQUIP
  timeToCollision @10 :Float32;        # s, FCA11
  relativeSpeed @11 :Float32;          # m/s, FCA11
  cruiseMode @12 :UInt8;               # SCC12 ACCMode
  cruiseAccel @13 :Float32;            # m/s^2, SCC12 aReqRaw: what the car's cruise control asks for
  leadSeen @14 :Bool;                  # SCC11 ACC_ObjStatus
  leadDistance @15 :Float32;           # m, SCC11
  leadSpeed @16 :Float32;              # m/s, relative, SCC11
  brakePressure @17 :Float32;          # bar, ESP12 CYL_PRES
  accel @18 :Float32;                  # m/s^2, ESP12 LONG_ACCEL
  sentByOpenpilot @19 :Bool;           # WhiskersPilot sends FCA11 in the radar's place
  frames @20 :UInt16;                  # of FCA11 from the radar since the last message, about 5
}

# WhiskersPilot: something to come back to in this drive, from researchd.
struct WhiskersMark @0xb86e6369214c01c8 {
  kind @0 :Kind;
  segment @1 :UInt16;                  # the minute of the drive
  detail @2 :Text;
  value @3 :Float32;

  enum Kind {
    bookmark @0;
    factoryBraking @1;                 # the car's own emergency braking. value: m/s^2
    factoryWarning @2;                 # its warning alone
    factoryAebLost @3;                 # it was on, and isn't anymore
    openpilotWarning @4;               # WhiskersPilot's forward collision warning
    hardBraking @5;                    # whoever braked. value: m/s^2
    recordingIncomplete @6;            # detail: what is missing
    modeChanged @7;                    # detail: what changed
  }
}

struct CustomReserved8 @0xf416ec09499d9d19 {
}

struct CustomReserved9 @0xa1680744031fdb2d {
}

# WhiskersPilot: what the map knows about the road ahead, from mapinfod, once a second. Not valid without a map with these details or a good GPS
# fix. Everything here is only as good as the map: something missing means nothing.
struct WhiskersMapInfo @0xcb9fd56c7057593a {
  speedLimit @0 :Float32;        # m/s, 0 if unknown
  nextSpeedLimit @1 :Float32;    # m/s, the next different one, 0 if unknown
  nextSpeedLimitDistance @2 :Float32;  # m
  stops @3 :List(Stop);          # nearest first, along the route, or along this road as far as there is only one way to go
  curves @4 :List(Curve);        # nearest first, the same way
  onRoute @5 :Bool;              # distances are along the active route
  roadName @6 :Text;
  source @7 :Text;               # the map file, for the log
  reach @8 :Float32;             # m of road ahead that this is about. No curve within it means straight, beyond it the map doesn't say
  usualStops @9 :List(Stop);     # where every drive so far has stopped, for the warning and the screen. The planner must not use them:
                                 # they are in stops too when the driver has let the car stop there (WhiskersLearnedStops)
  highwayDistance @10 :Float32;  # m to where the ramp that the car is on, coming from a street, becomes a highway. 0 if it isn't on one, or that isn't sure
  highwayLimit @11 :Float32;     # m/s, the limit there, 0 if unknown
  motorway @12 :Bool;             # the car is on a motorway and stays on it for the next 250 m: no signs or lights to stop for, but a toll booth may have some
  branches @13 :List(Branch);    # nearest first, the roads that leave ours, as far as it is clear which way ours goes on. Without a route only
  exits @14 :List(Exit);         # from the main lanes of a highway: the next ramp that leaves to each side. Without a route only
  onRamp @15 :Bool;              # the car is on a ramp

  struct Exit {
    distance @0 :Float32;        # m to where the ramp begins
    right @1 :Bool;              # it leaves to the right
    curves @2 :List(Curve);      # on it, as far as it doesn't fork, nearest first. Distances from the car
  }

  struct Branch {
    distance @0 :Float32;        # m to the middle of the crossing
    heading @1 :Float32;         # degrees from our direction to its own, to the right positive
    service @2 :Bool;            # a driveway or a parking lot
  }

  struct Stop {
    distance @0 :Float32;        # m to where the car has to stand, negative once it is past
    kind @1 :Kind;
    facesUs @2 :Bool;            # the map says that it is for our direction. If false, it may be for the crossing road
    basis @3 :Basis;
    roadEnds @4 :Bool;           # with an expected one: the road ends there, at another one, so the car has to turn off and slow down in any case
  }

  enum Basis {
    mapped @0;                   # in OpenStreetMap
    published @1;                # in a state's or a city's own list
    expected @2;                 # nobody has seen one, but where roads meet like this there usually is. facesUs is false
    learned @3;                  # the car has stopped there before
  }

  struct Curve {
    start @0 :Float32;           # m
    end @1 :Float32;             # m
    radius @2 :Float32;          # m, where it is tightest
    heading @3 :Float32;         # degrees the road turns by, to the right positive
    advisorySpeed @4 :Float32;   # m/s, if the map has a sign for it, else 0
  }

  enum Kind {
    stopSign @0;
    signal @1;
    yield @2;
    railroad @3;
  }
}

# WhiskersPilot: why the car drives slower than upstream would have it, from plannerd with every plan, while one of these settings is on.
struct WhiskersSpeedPlan @0xc2243c65e0340384 {
  slowedBy @0 :Reason;           # what decided the acceleration
  planned @1 :Float32;           # m/s^2, before
  accel @2 :Float32;             # m/s^2, after
  mapCurve @3 :Wish;
  earlySlowdown @4 :Wish;
  unansweredStop @5 :Wish;
  approach @6 :Approach;
  learnedCurve @7 :Wish;
  learnedStop @8 :Wish;
  seenStop @9 :Wish;
  cameraSlowdown @10 :Wish;
  routeTurn @11 :Wish;
  tightBend @12 :Wish;
  laneEnds @13 :Wish;
  mergeRoom @14 :Wish;
  signalTurn @15 :Wish;
  signalExit @16 :Wish;

  struct Approach {              # whiskers/approach.py: one rule for stops, curves and cars ahead
    reason @0 :Text;             # what decides now: even, curve, lead, stop or nothing
    holding @1 :Bool;            # standing after a stop, until the driver presses the gas
    stopping @2 :Bool;           # a complete stop is being made...
    stopDistance @3 :Float32;    # ...in this many m
    even @4 :Float32;            # m/s^2 of braking that each part asks for, 0 for none
    curve @5 :Float32;
    lead @6 :Float32;
    stop @7 :Float32;
    curveSpeed @8 :Float32;      # m/s, the lowest that the bends in the model's plan allow
    push @9 :Float32;            # m/s^2 of Keep Up Speed, 0 while it is off
    sign @10 :Float32;           # m/s^2 of braking for a stop sign on the map, or the end of the road
    junction @11 :Float32;       # and for a crossing that should have a stop sign
    signDistance @12 :Float32;   # m to the one on the map, 0 for none
  }

  struct Wish {
    active @0 :Bool;
    accel @1 :Float32;           # m/s^2
    speed @2 :Float32;           # m/s it is slowing down to
    distance @3 :Float32;        # m to where that speed is wanted
    why @4 :Text;                # for the log: why it began, or ended
  }

  enum Reason {
    nothing @0;
    mapCurve @1;
    earlySlowdown @2;
    unansweredStop @3;
    learnedCurve @4;
    learnedStop @5;
    seenStop @6;
    cameraSlowdown @7;
    routeTurn @8;
    tightBend @9;
    laneEnds @10;
    mergeRoom @11;
    signalTurn @12;
    signalExit @13;
  }
}

# WhiskersPilot: the one-stop brake test, from plannerd while it is on for this drive. See whiskers/brake_test.py.
struct WhiskersBrakeTest @0x9ccdc8676701b412 {
  step @0 :Step;
  reason @1 :Reason;             # why it can't run, didn't start, or ended early
  accel @2 :Float32;             # m/s^2, what the test asks for while it controls the speed, 0 otherwise
  braked @3 :Float32;            # m/s^2, positive: the hardest braking the car has held for 0.3 s in this test
  countdown @4 :Float32;         # s until it brakes, while holding the speed

  enum Step {
    off @0;                      # over, and nothing left to say
    unavailable @1;              # it can't run on this drive: see reason
    ready @2;                    # waiting for Set. With a reason: why the last try didn't start or stopped before braking
    speedUp @3;                  # going to the test's speed
    hold @4;                     # at that speed, about to brake
    brake @5;
    done @6;                     # the car stands, and is held until the driver goes on
    finished @7;                 # the driver has gone on after a stop: normal driving, with the result still on the screen
    ended @8;                    # the driver or a disengagement ended it early: normal driving
  }

  enum Reason {
    none @0;
    strongBrakingOff @1;         # Stronger Emergency Braking is off, so 6 m/s^2 would never reach the brakes
    noSpeedControl @2;           # the car's own cruise control has the gas and brake
    tooSlow @3;                  # Set was pressed below the test's range of speeds
    tooFast @4;
    notEngaged @5;               # Set was pressed, but WhiskersPilot didn't take the speed
    carAhead @6;
    curve @7;
    speedNotReached @8;
    handingBack @9;              # WhiskersPilot was giving up control for another reason
    gas @10;                     # the driver pressed it, and so on
    brake @11;
    cancel @12;
    steering @13;
    disengaged @14;
    notStopped @15;              # the car didn't stop in time
    signal @16;                  # a turn signal was on
    button @17;                  # the driver pressed another button
    fault @18;                   # the car reported a cruise fault
    wouldSlow @19;               # the planner or the model wants to slow down or stop for something
  }
}

# WhiskersPilot: whether somebody is there, going by the wheel, the pedals and the buttons, from selfdrived. No camera is involved.
struct WhiskersAttention @0xcd96dafb67a082d0 {
  sinceInput @0 :Float32;        # s since the driver last touched the wheel, a pedal or a button
  state @1 :State;
  sinceAlert @2 :Float32;        # s that a take-over alert has gone unanswered, 0 without one

  enum State {
    fine @0;
    asking @1;                   # "Are You There?" is on the screen
    unanswered @2;               # a take-over alert, and no answer yet
    stopping @3;                 # nobody answered: plannerd brings the car to a stop
    stopped @4;
  }
}

# WhiskersPilot: something to say out loud, from voiced to soundd. An alert always goes first.
struct WhiskersSpeech @0xb057204d7deadf3f {
  id @0 :UInt32;                 # a new one for each sentence. 0: nothing to say, and stop what is being said
  clips @1 :List(Text);          # names of the recordings in selfdrive/assets/whiskers/voice, in order, without the extension
  text @2 :Text;                 # the same sentence, for the log
}

# WhiskersPilot: roadwork and weather on the way, from roadinfod.
struct WhiskersRoadConditions @0xbd443b539493bc68 {
  notices @0 :List(Notice);      # the most important first

  struct Notice {
    kind @0 :Kind;
    distance @1 :Float32;        # m along the route, 0 if it is here, -1 if it isn't known
    title @2 :Text;              # short, for the screen
    severe @3 :Bool;
    source @4 :Text;
    id @5 :Text;                 # the same for as long as it is the same notice
  }

  enum Kind {
    roadwork @0;
    closure @1;
    weather @2;
  }
}

# WhiskersPilot: what keeps the car's sides between the lines, from controlsd with every picture. See whiskers/lane_guard.py.
struct WhiskersLaneGuard @0xfc6241ed8877b611 {
  accel @0 :Float32;             # m/s^2 of lateral acceleration added to the driving model's, to the right positive
  wanted @1 :Float32;            # the same before the limit on how fast it may change
  left @2 :Side;
  right @3 :Side;
  ready @4 :Bool;                # WhiskersPilot steers, and the driver neither steers nor signals nor changes lanes

  struct Side {
    trust @0 :Float32;           # 0 to 1: how much this side counts
    gap @1 :Float32;             # m between the car's side and the line, negative over it. Means nothing without trust
    edge @2 :Bool;               # it is the road's edge, because there is no line
  }
}

# WhiskersPilot: stop signs and traffic lights that the road camera sees, joined with the map's, from signsd a few times a second. See
# whiskers/road_signs.py. Not valid while neither the camera nor the map can say anything.
struct WhiskersRoadSigns @0xa30662f84033036c {
  frameId @0 :UInt32;            # the road camera's picture that was looked at last
  stops @1 :List(Stop);          # places where the car may have to stand, nearest first
  seen @2 :List(Seen);           # everything the network found in that picture
  looking @3 :Bool;              # the camera is being looked at. If false, all of this is from the map
  executionTime @4 :Float32;     # s for one picture, all pieces of the network together
  slowestPart @6 :Float32;       # s for the slowest of them. More than the driving model leaves free is too long
  why @5 :Text;                  # why it isn't looking
  line @7 :Float32;              # m from the camera to the painted line ahead, 0 for none. Only looked for close to a stop
  band @8 :Float32;              # m to what this one picture shows as a line, also if it may be a seam or a shadow, 0 for none
  roadFrom @9 :Float32;          # m, from here...
  roadTo @10 :Float32;           # ...to here this one picture shows the road so well that a line would be seen. 0 if it doesn't

  struct Stop {
    id @0 :UInt32;               # the same for the same place
    kind @1 :WhiskersMapInfo.Kind;
    distance @2 :Float32;        # m to where the car has to stand, negative once it is past
    action @3 :Action;
    lamp @4 :Lamp;               # of a light
    camera @5 :Bool;             # the camera sees it
    strong @6 :Bool;             # and has for longer
    onMap @7 :Bool;
    sure @8 :Bool;               # the map is sure that it is there and for our direction
    clearLooks @9 :UInt16;       # pictures in a row with a clear view of the map's place and no sign there
    side @10 :Float32;           # m to the right of straight ahead
    height @11 :Float32;         # m, how large the sign or light really is, from how it grew
    why @12 :Text;               # for the log
  }

  struct Seen {
    kind @0 :WhiskersMapInfo.Kind;
    score @1 :Float32;
    lamp @2 :Lamp;
    left @3 :Float32;            # pixels of the network's picture, 1920 x 1088
    top @4 :Float32;
    right @5 :Float32;
    bottom @6 :Float32;
  }

  enum Action {
    nothing @0;                  # the driving model decides
    slow @1;
    stop @2;
  }

  enum Lamp {
    other @0;                    # off, turned away, or not clear
    red @1;
    yellow @2;
    green @3;
  }
}

# WhiskersPilot: what keeps the car to the right on roads without lane lines, from controlsd with every picture. See whiskers/keep_right.py.
struct WhiskersKeepRight @0xc86a3d38d13eb3ef {
  accel @0 :Float32;             # m/s^2 of lateral acceleration added to the driving model's, to the right positive
  wanted @1 :Float32;            # the same before the limit on how fast it may change
  ready @2 :Bool;                # WhiskersPilot steers, and neither the driver nor a signal, a blind spot or a one-way road speaks against it
  unmarked @3 :Float32;          # 0 to 1: no lane lines
  trust @4 :Float32;             # 0 to 1: how much the road's edges count
  width @5 :Float32;             # m between the road's edges, 0 where they aren't clear
  gap @6 :Float32;               # m between the car's right side and the road's edge, two seconds ahead at most
  target @7 :Float32;            # m that it should be there
  givingWay @8 :Bool;            # the driving model goes around something
}

# WhiskersPilot: what earlier drives of the road that the car is on have in common, from roadmemd once a second. See whiskers/road_memory.py. Not
# valid on a road that it doesn't remember. No places, names or times: only how far ahead things are, and how well they are known.
struct WhiskersRoadMemory @0xa4f1eb3323f5f582 {
  here @0 :Seen;                 # this place
  until @1 :Float32;             # m ahead for which it is clear where the way goes
  fork @2 :Bool;                 # it ends there because some drives went one way and some another
  usualSpeed @3 :Float32;        # m/s, without a car ahead. NaN for this and the next five: not known
  speedByHand @4 :Float32;       # m/s, when a person had the pedals
  setSpeed @5 :Float32;          # m/s, what was set
  lanePosition @6 :Float32;      # m that the car sits to the right of the lane's middle while WhiskersPilot steers...
  lanePositionByHand @7 :Float32;  # ...and while a person does
  laneWidth @8 :Float32;         # m
  stops @9 :List(Stop);          # nearest first
  curves @10 :List(Curve);
  spots @11 :List(Spot);
  disputed @12 :List(Float32);   # m to stop signs on the map that people always drove past without slowing down. For the log: the sign stays
  drives @13 :UInt16;            # learned so far
  roadLength @14 :Float32;       # km, the same

  struct Seen {
    passes @0 :UInt8;            # drives over it
    times @1 :UInt8;             # of them it was so in this many...
    days @2 :UInt8;              # ...on this many days
    learned @3 :Bool;            # three times, on two days, and in four of five
  }

  struct Stop {
    distance @0 :Float32;        # m to where the first in line stands, negative once it is past
    seen @1 :Seen;
    always @2 :Bool;             # every drive stopped here, as at a stop sign. Otherwise it is a light, or depends on the traffic
    sure @3 :Bool;               # and often enough to act on it
    spread @4 :Float32;          # m between the drives
    brakedFrom @5 :Float32;      # m before the line. NaN: not known
  }

  struct Curve {
    start @0 :Float32;           # m, negative inside it
    tight @1 :Float32;           # m to where it is half as tight as it gets
    end @2 :Float32;             # m
    radius @3 :Float32;          # m, as driven, where it is tightest
    heading @4 :Float32;         # degrees to the right
    seen @5 :Seen;
    speed @6 :Float32;           # m/s that suits it: as people took it, or what is comfortable in such a bend
    room @7 :Float32;            # m, the least there was between the car and the line on the inside while WhiskersPilot steered. NaN: not known
    cuts @8 :Bool;               # it gets too close to that line here, and not only once
  }

  struct Spot {
    start @0 :Float32;           # m
    end @1 :Float32;             # m
    kind @2 :Kind;
    seen @3 :Seen;
    size @4 :Float32;            # rough: m/s^2 of the jolt. slow: m/s under the set speed

    enum Kind {
      rough @0;
      slow @1;                   # WhiskersPilot stays under the set speed for no reason that can be seen
      help @2;                   # the driver steered or braked against it
    }
  }
}
