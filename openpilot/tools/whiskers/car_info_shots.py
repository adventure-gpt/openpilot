"""Pictures of what the car's own sensors put on the driving screen, for ui_shots.py (WhiskersPilot).

The camera is painted, once as a bright day and once as a dark night, to see that everything reads on both. All values are made up.
"""
from __future__ import annotations

import numpy as np

from openpilot.cereal import messaging
from openpilot.selfdrive.ui.ui_state import ui_state

WIDTH, HEIGHT = 1928, 1208
SERVICES = ['carState', 'carParams', 'extrinsicsCalibration', 'modelV2', 'radarState', 'whiskersCarState', 'whiskersMapInfo']
PARAMS = ("WhiskersBlindSpotMarks", "WhiskersLeadMarker", "WhiskersSpeedLimitSign", "WhiskersOutsideTemp", "WhiskersTirePressure")
OFFER, FOLLOWS = "WhiskersLimitPress", "WhiskersAutoSetSpeed"  # off unless chosen
PSI, MPH = 6.894757, 0.44704


def painted(sky: int, road: int) -> bytes:
  """An NV12 picture: a sky above, a road below."""
  luma = np.full((HEIGHT, WIDTH), sky, np.uint8)
  luma[HEIGHT // 2:] = road
  return luma.tobytes() + np.full(WIDTH * HEIGHT // 2, 128, np.uint8).tobytes()


BRIGHT, DARK = painted(235, 165), painted(18, 34)

EVERYTHING = {"left": True, "right": True, "signal": "", "lead": (26.0, -6.0, True), "temperature": 1.0, "low": (False, False, False, True),
              "psi": (35, 36, 34, 24), "limit": 65, "next": (45, 150.0)}
NOTHING = {"left": False, "right": False, "signal": "", "lead": None, "temperature": None, "low": (), "psi": (), "limit": 0, "next": None}


def messages(data: dict):
  m = messaging.new_message('carState', valid=True)
  cs = m.carState
  cs.vEgo = cs.vEgoCluster = data.get("v_ego", 27.0)
  cs.vCruiseCluster = 105.0
  cs.leftBlindspot, cs.rightBlindspot = data["left"], data["right"]
  cs.leftBlinker, cs.rightBlinker = data["signal"] == "left", data["signal"] == "right"
  yield 'carState', m

  m = messaging.new_message('carParams', valid=True)
  m.carParams.openpilotLongitudinalControl = True
  yield 'carParams', m

  m = messaging.new_message('extrinsicsCalibration', valid=True)
  m.extrinsicsCalibration.calStatus = 'calibrated'
  m.extrinsicsCalibration.rpyCalib = [0.0, 0.0, 0.0]
  m.extrinsicsCalibration.height = [1.22]
  yield 'extrinsicsCalibration', m

  m = messaging.new_message('modelV2', valid=True)
  model = m.modelV2
  ahead = [float(x) for x in np.linspace(0, 1, 33) ** 2 * 120]
  flat = [0.0] * 33
  model.position.x, model.position.y, model.position.z = ahead, flat, flat
  model.acceleration.x = flat
  for line, y in zip(model.init('laneLines', 4), (-5.4, -1.8, 1.8, 5.4), strict=True):
    line.x, line.y, line.z = ahead, [y] * 33, [1.22] * 33
  for edge, y in zip(model.init('roadEdges', 2), (-7.0, 7.0), strict=True):
    edge.x, edge.y, edge.z = ahead, [y] * 33, [1.22] * 33
  model.laneLineProbs = [0.5, 0.9, 0.9, 0.5]
  model.roadEdgeStds = [0.3, 0.3]
  yield 'modelV2', m

  m = messaging.new_message('radarState', valid=True)
  if data["lead"] is not None:
    lead = m.radarState.leadOne
    lead.present = True
    lead.dRel, lead.vRel, lead.radar = data["lead"]
  yield 'radarState', m

  m = messaging.new_message('whiskersCarState', valid=True)
  state = m.whiskersCarState
  state.blindSpotsWatched = True
  if data["temperature"] is not None:
    state.outsideTempValid, state.outsideTemp = True, data["temperature"]
  state.tireLow = list(data["low"])
  state.tirePressures = [p * PSI for p in data["psi"]]
  state.dashSpeedLimit = data["limit"] * MPH
  state.setSpeedOffer = data.get("offer", 0) * 1.6
  state.setSpeedByLimit = data.get("by_limit", False)
  state.angleSteering, state.angleSteeringWhy, state.angleSteeringAgainIn = data.get("angle", "ready"), data.get("why", "none"), data.get("again_in", 0)
  yield 'whiskersCarState', m

  m = messaging.new_message('whiskersMapInfo', valid=True)
  if data["next"] is not None:
    m.whiskersMapInfo.nextSpeedLimit, m.whiskersMapInfo.nextSpeedLimitDistance = data["next"][0] * MPH, data["next"][1]
  yield 'whiskersMapInfo', m


def check_car_info(params, view, shot, selfdrive) -> None:
  """view: the onroad view. shot(name, count, each) renders and returns the screen. selfdrive: the publisher of selfdriveState."""
  from msgq.visionipc import VisionIpcServer
  from openpilot.cereal.visionipc import VisionStreamType
  from openpilot.selfdrive.navigation import destinations
  from openpilot.selfdrive.ui.whiskers.overlays import Overlays, Zones, angle_steering

  camera = VisionIpcServer("camerad")
  camera.create_buffers(VisionStreamType.VISION_STREAM_NARROW_ROAD, 4, WIDTH, HEIGHT)
  camera.start_listener()
  pm = messaging.PubMaster(SERVICES)
  frame = 0
  angle_steering.LASTS = 0  # a picture takes only a few frames

  def picture(name: str, data: dict, image: bytes = BRIGHT, alert: str = "") -> np.ndarray:
    state = messaging.new_message('selfdriveState', valid=True)
    ss = state.selfdriveState
    ss.state, ss.enabled, ss.active = 'enabled', True, True
    if alert:
      ss.alertText1, ss.alertSize, ss.alertStatus = alert, 'small', 'normal'
    def feed() -> None:
      nonlocal frame
      frame += 1
      camera.send(VisionStreamType.VISION_STREAM_NARROW_ROAD, image, frame, frame, frame)
      for service, m in messages(data):
        pm.send(service, m)
      selfdrive.send('selfdriveState', state)

    shot(name, 2, feed, save=False)
    view.overlays = Overlays(view)  # nothing held over from the picture before
    screen = shot(name, 14, feed)
    assert not view.overlays.failed, f"{name}: {view.overlays.failed}"
    return screen.copy()

  def units(metric: bool) -> None:
    params.put_bool("IsMetric", metric, block=True)
    ui_state.update_params()

  units(False)
  picture("car_info_all_bright", EVERYTHING)
  picture("car_info_all_dark", EVERYTHING, DARK)
  picture("car_info_all_signal_right", EVERYTHING | {"signal": "right"})
  for name, change in (("blind_spot", {"left": True}), ("blind_spot_signal", {"left": True, "signal": "left"}),
                       ("lead_radar", {"lead": (40.0, 0.0, True)}), ("lead_camera", {"lead": (18.0, -3.0, False)}),
                       ("lead_closing_fast", {"lead": (12.0, -8.0, True)}), ("speed_limit", {"limit": 35}),
                       ("temperature", {"temperature": 22.0}), ("tire_low", {"low": (False, True, False, False), "psi": (35, 27, 34, 35)}),
                       ("tires_no_pressure", {"low": (True, False, False, False)})):
    picture(f"car_info_{name}", NOTHING | change)
  params.put(OFFER, 2, block=True)
  picture("car_info_offer_up", EVERYTHING | {"offer": 70})
  picture("car_info_offer_down", EVERYTHING | {"limit": 35, "next": None, "offer": 40}, DARK)
  params.put(OFFER, 0, block=True)
  params.put_bool(FOLLOWS, True, block=True)
  picture("car_info_set_by_limit", EVERYTHING | {"limit": 60, "by_limit": True})
  params.put_bool(FOLLOWS, False, block=True)
  long = EVERYTHING | {"lead": (118.0, -12.0, False), "temperature": -40.0, "low": (True, True, True, True), "psi": (20, 21, 22, 23), "limit": 85,
                       "next": (75, 340.0)}
  picture("car_info_long", long, DARK)
  picture("car_info_rain", EVERYTHING, DARK, "Rain: Leave More Room")
  picture("car_info_ice", EVERYTHING, BRIGHT, "Ice Possible")
  picture("car_info_angle_paused", EVERYTHING | {"angle": "waits", "why": "retries", "again_in": 12}, BRIGHT, "Steer Tight Turns for Now")
  picture("car_info_angle_retries", EVERYTHING | {"angle": "waits", "why": "retries"})
  picture("car_info_angle_bend", EVERYTHING | {"angle": "waits", "why": "bend"}, DARK)
  picture("car_info_angle_hand", EVERYTHING | {"why": "hand"}, DARK)
  picture("car_info_angle_speed", EVERYTHING | {"why": "speed", "v_ego": 16.0})
  picture("car_info_angle_off", EVERYTHING | {"angle": "offFault"}, DARK)
  units(True)
  picture("car_info_metric", EVERYTHING)
  picture("car_info_metric_long", long, DARK)
  units(False)

  destinations.set_destination(params, destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
  ui_state.update_params()
  picture("car_info_navigation", EVERYTHING | {"signal": "left"})
  picture("car_info_navigation_long", long, DARK)
  picture("car_info_navigation_angle_off", EVERYTHING | {"angle": "offDropouts"})
  destinations.clear_destination(params)
  ui_state.update_params()

  # switched off, the places stay as they are without anything to say
  empty = picture("car_info_nothing", NOTHING)
  for param in PARAMS:
    params.put_bool(param, False, block=True)
  off = picture("car_info_off", EVERYTHING | {"lead": None, "next": None})
  zones = Zones(view._content_rect)
  for rect in (zones.speed_limit, zones.car_info, *zones.blind_spots):
    crop = (slice(int(rect.y), int(rect.y + rect.height)), slice(int(rect.x), int(rect.x + rect.width)))
    assert np.array_equal(empty[crop], off[crop]), "something is drawn while its setting is off"
  for param in PARAMS:
    params.remove(param)
  params.remove("IsMetric")
  ui_state.update_params()
