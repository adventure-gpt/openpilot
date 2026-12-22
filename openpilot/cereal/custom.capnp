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

# WhiskersPilot: what the route says about lanes, from navd once a second.
struct WhiskersNavState @0xaedffd8f31e7b55d {
  motorway @0 :Bool;             # the car is on a motorway: every lane goes its way
  laneGuides @1 :List(LaneGuide);  # nearest first

  struct LaneGuide {
    distance @0 :Float32;        # meters ahead along the route
    valid @1 :List(Bool);        # left to right, the lanes going the car's way: whether each stays on the route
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
}

# WhiskersPilot: the road the car is on, from the map, from roadd. Not valid without a map or a good GPS fix.
struct WhiskersRoad @0x80ae746ee2596b11 {
  oneWay @0 :Bool;               # every road the car can be on here goes one way, so no lane is for oncoming traffic
}

struct CustomReserved5 @0xa5cd762cd951a455 {
}

struct CustomReserved6 @0xf98d843bfd7004a3 {
}

struct CustomReserved7 @0xb86e6369214c01c8 {
}

struct CustomReserved8 @0xf416ec09499d9d19 {
}

struct CustomReserved9 @0xa1680744031fdb2d {
}

struct CustomReserved10 @0xcb9fd56c7057593a {
}

struct CustomReserved11 @0xc2243c65e0340384 {
}

struct CustomReserved12 @0x9ccdc8676701b412 {
}

struct CustomReserved13 @0xcd96dafb67a082d0 {
}

struct CustomReserved14 @0xb057204d7deadf3f {
}

struct CustomReserved15 @0xbd443b539493bc68 {
}

struct CustomReserved16 @0xfc6241ed8877b611 {
}

struct CustomReserved17 @0xa30662f84033036c {
}

struct CustomReserved18 @0xc86a3d38d13eb3ef {
}

struct CustomReserved19 @0xa4f1eb3323f5f582 {
}
