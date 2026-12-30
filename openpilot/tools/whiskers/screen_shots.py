"""The night screen, the larger text and every alert, as pictures and through the layout check (WhiskersPilot). Part of ui_shots.py.

The camera's picture is a drawn road, the messages are real ones. Nothing here says how the model or a real camera would behave.
"""
from __future__ import annotations

import time

import numpy as np

from openpilot.cereal import log, messaging
from openpilot.common.params import Params

WIDTH, HEIGHT = 1928, 1208  # the 3X's road camera
HORIZON = 604
LONG_STREET = "North Martin Luther King Junior Boulevard Southwest"
LONG_TOWARD = "toward Downtown, the Convention Center and the International Airport"


def road_picture(night: bool) -> np.ndarray:
  """A road to the horizon as an NV12 frame: by day under a pale sky, at night lit by headlights and the car ahead's tail lights."""
  y, x = np.mgrid[0:HEIGHT, 0:WIDTH]
  depth = np.clip((y - HORIZON) / (HEIGHT - HORIZON), 0, 1)
  rgb = np.empty((HEIGHT, WIDTH, 3), dtype=np.float32)
  rgb[:] = (10, 12, 22) if night else (205, 222, 245)
  ground = y >= HORIZON
  rgb[ground] = (14, 14, 14) if night else (96, 104, 80)
  road = ground & (np.abs(x - WIDTH / 2) < 40 + depth * 1100)
  rgb[road] = (34, 34, 36) if night else (112, 112, 116)
  if night:
    for cx in (WIDTH * 0.4, WIDTH * 0.6):  # where the headlights reach
      glow = np.exp(-(((x - cx) / 330) ** 2 + ((y - HEIGHT * 0.8) / 130) ** 2))
      rgb += (glow * road)[..., None] * np.array((120, 112, 90), dtype=np.float32)
    lamp, red = (255, 210, 130), (255, 40, 30)
    for cx, cy, color in ((WIDTH / 2 - 55, 700, red), (WIDTH / 2 + 55, 700, red), (300, 430, lamp), (1600, 380, lamp)):
      rgb[(x - cx) ** 2 + (y - cy) ** 2 < 13 ** 2] = color
  else:
    car = (np.abs(x - WIDTH / 2) < 80) & (y > 650) & (y < 735)
    rgb[car] = (60, 66, 80)
  for side in (-1, 1):
    line = ground & (np.abs(x - (WIDTH / 2 + side * (20 + depth * 520))) < 2 + depth * 12) & ((depth * 14).astype(int) % 2 == 0)
    rgb[line] = (150, 150, 140) if night else (240, 240, 235)
  r, g, b = np.clip(rgb, 0, 255).transpose(2, 0, 1)
  luma = 0.299 * r + 0.587 * g + 0.114 * b
  u, v = (b - luma) * 0.564 + 128, (r - luma) * 0.713 + 128
  uv = np.stack([u[::2, ::2], v[::2, ::2]], axis=-1).reshape(HEIGHT // 2, WIDTH)
  return np.concatenate([np.clip(luma, 0, 255), np.clip(uv, 0, 255)]).astype(np.uint8)


def every_alert(CP) -> list:
  """Each different alert that selfdrived can send, from events.py, with the callbacks filled in as for a Sonata."""
  from openpilot.selfdrive.selfdrived.events import EVENTS
  from openpilot.whiskers import sign_camera_off
  CS = messaging.new_message('carState').carState
  sm = messaging.SubMaster(['extrinsicsCalibration', 'deviceState', 'modelV2', 'longitudinalPlan', 'driverMonitoringState', 'vehicleParameters',
                            'testJoystick', 'whiskersModelState', 'whiskersNavState', 'managerState', 'carOutput', 'pandaStates'])
  found = {}
  for events in EVENTS.values():
    for alert in events.values():
      if callable(alert):
        try:
          alert = alert(CP, CS, sm, False, 100, log.LongitudinalPersonality.standard)
        except Exception:
          continue  # one that needs more than these messages: its texts are built like the others'
      if alert.alert_size != log.SelfdriveState.AlertSize.none and alert.alert_text_1:
        found[(alert.alert_text_1, alert.alert_text_2, str(alert.alert_size))] = alert
  for first, second in (sign_camera_off.OFF, sign_camera_off.OFF_FOR_THE_ROUTE, *sign_camera_off.LOST.values()):  # a notice, in no list of events.py
    found[(first, second, "mid")] = sign_camera_off.notice(first, second)
  return list(found.values())


class Scene:
  """The messages of a drive, sent with every frame of a shot."""

  def __init__(self, layout):
    from msgq.visionipc import VisionIpcServer
    from openpilot.cereal.visionipc import VisionStreamType
    from openpilot.selfdrive.ui.layouts.main import MainState
    self.view = layout._layouts[MainState.ONROAD]
    self.stream = VisionStreamType.VISION_STREAM_NARROW_ROAD
    self.camera = VisionIpcServer("camerad")
    self.camera.create_buffers(self.stream, 4, WIDTH, HEIGHT)
    self.camera.start_listener()
    self.pictures = {night: road_picture(night).tobytes() for night in (False, True)}
    self.pm = messaging.PubMaster(['modelV2', 'radarState', 'extrinsicsCalibration', 'carState', 'selfdriveState', 'wideRoadCameraState',
                                   'whiskersCarState', 'navInstruction', 'whiskersModelState', 'longitudinalPlan'])
    self.night = False
    self.state = "enabled"
    self.speed, self.gear = 31.3, "unknown"
    self.alert = None
    self.maneuver = None  # (street, toward) while the navigation is beside the picture
    self.frame = 0

  def send(self) -> None:
    self.frame += 1
    self.camera.send(self.stream, self.pictures[self.night], self.frame, self.frame, self.frame)
    x = np.linspace(0, 1, 33) ** 2 * 190

    def line(target, offset):
      target.x, target.y, target.z = x.tolist(), np.full(33, offset).tolist(), np.zeros(33).tolist()
    m = messaging.new_message('modelV2', valid=True)
    model = m.modelV2
    line(model.position, 0.)
    for lane, offset in zip(model.init('laneLines', 4), (-5.4, -1.8, 1.8, 5.4), strict=True):
      line(lane, offset)
    for edge, offset in zip(model.init('roadEdges', 2), (-7.2, 7.2), strict=True):
      line(edge, offset)
    model.laneLineProbs, model.roadEdgeStds = [0.4, 0.9, 0.9, 0.4], [0.5, 0.5]
    model.acceleration.x = np.zeros(33).tolist()
    self.pm.send('modelV2', m)
    m = messaging.new_message('radarState', valid=True)
    lead = m.radarState.leadOne
    lead.present, lead.dRel, lead.yRel, lead.vRel = True, 28., 0., -2.
    self.pm.send('radarState', m)
    m = messaging.new_message('extrinsicsCalibration', valid=True)
    m.extrinsicsCalibration.calStatus, m.extrinsicsCalibration.rpyCalib, m.extrinsicsCalibration.height = 'calibrated', [0., 0., 0.], [1.22]
    self.pm.send('extrinsicsCalibration', m)
    m = messaging.new_message('carState', valid=True)
    m.carState.vEgo, m.carState.vEgoCluster, m.carState.vCruiseCluster = self.speed, self.speed, 112.7
    m.carState.gearShifter, m.carState.standstill = self.gear, self.speed == 0
    self.pm.send('carState', m)
    m = messaging.new_message('wideRoadCameraState', valid=True)
    m.wideRoadCameraState.exposureValPercent = 100. if self.night else 12.
    self.pm.send('wideRoadCameraState', m)
    m = messaging.new_message('whiskersCarState', valid=True)
    m.whiskersCarState.headlights = 'on' if self.night else 'off'
    self.pm.send('whiskersCarState', m)
    m = messaging.new_message('selfdriveState', valid=True)
    ss = m.selfdriveState
    ss.state, ss.enabled = self.state, self.state != 'disabled'
    ss.active = ss.enabled
    if self.alert is not None:
      a = self.alert
      ss.alertText1, ss.alertText2, ss.alertSize, ss.alertStatus = a.alert_text_1, a.alert_text_2, a.alert_size, a.alert_status
    self.pm.send('selfdriveState', m)
    m = messaging.new_message('navInstruction', valid=self.maneuver is not None)
    ni = m.navInstruction
    if self.maneuver is not None:
      ni.maneuverType, ni.maneuverModifier = 'turn', 'right'
      ni.maneuverPrimaryText, ni.maneuverSecondaryText = self.maneuver
      ni.maneuverDistance, ni.distanceRemaining, ni.timeRemaining = 1900., 1_255_000., 47_100.
    self.pm.send('navInstruction', m)
    m = messaging.new_message('whiskersModelState', valid=True)
    m.whiskersModelState.activeModel, m.whiskersModelState.knavAvailable = 'stock', False
    m.whiskersModelState.knavError = 'too slow on this device'
    self.pm.send('whiskersModelState', m)


def run(layout, shot, checker) -> None:
  """shot(name, count, each, save) renders `count` frames, calling `each` before every one, checks the layout and saves the picture."""
  from opendbc.car.structs import car
  from openpilot.selfdrive.navigation import destinations
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.selfdrive.ui.whiskers import large_text, night
  from openpilot.system.ui.lib.application import MousePos

  params = Params()
  params.put_bool("AlphaLongitudinalEnabled", True, block=True)
  ui_state.update_params()
  ui_state.is_metric = False
  scene = Scene(layout)
  view = scene.view
  # not the seconds of a drive: a shot's frames follow each other as fast as they can be drawn
  night.ENTER_AFTER, night.FADE_DOWN, night.FADE_UP, night.ALERT_HOLD, night.SIGNAL_HOLD = 0.05, 0.1, 0.001, 0.05, 0.05

  def setting(param: str, on: bool) -> None:
    params.put_bool(param, on, block=True)
    view.night._read_at = None
    large_text.refresh()

  def picture(name: str, count: int = 12) -> None:
    shot(name, count, scene.send, True)

  def navigate(on: bool) -> None:
    if on:
      destinations.set_destination(params, destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
      scene.maneuver = (LONG_STREET, LONG_TOWARD)
    else:
      destinations.clear_destination(params)
      scene.maneuver = None
    ui_state.update_params()

  setting("WhiskersNightScreen", False)
  setting("WhiskersLargeText", False)
  view.night.reset()
  for is_night, time_of_day in ((False, "day"), (True, "night")):
    scene.night = is_night
    for state, name in (("enabled", "engaged"), ("disabled", "disengaged")):
      scene.state = state
      picture(f"screen_{time_of_day}_{name}")
      assert view._hud_renderer.calm == 0, "the setting is off"
  scene.state = "enabled"
  navigate(True)
  picture("screen_night_navigation")

  setting("WhiskersNightScreen", True)
  navigate(False)
  scene.night = False
  picture("screen_day_setting_on", 20)
  assert view._hud_renderer.calm == 0, "calm by day"
  scene.night = True

  def calm() -> None:
    deadline = time.monotonic() + 10
    while view._hud_renderer.calm < 1:
      assert time.monotonic() < deadline, "the screen never got calm in the dark"
      view.night._hold_until = 0.0
      picture("screen_night_calm", 3)
  calm()
  picture("screen_night_calm")
  scene.state = "disabled"
  picture("screen_night_calm_disengaged")
  scene.state = "enabled"
  # the navigation far from a turn leaves the screen calm
  navigate(True)
  picture("screen_night_calm_navigation")
  assert view._hud_renderer.calm == 1
  navigate(False)

  alerts = every_alert(car.CarParams(brand="hyundai", carFingerprint="HYUNDAI_SONATA", openpilotLongitudinalControl=True, minSteerSpeed=14.,
                                     minEnableSpeed=14.))
  critical = [a for a in alerts if a.alert_status == log.SelfdriveState.AlertStatus.critical]
  prompts = [a for a in alerts if a.alert_status == log.SelfdriveState.AlertStatus.userPrompt]
  from openpilot.whiskers import sign_camera_off
  sign_camera = {"off": sign_camera_off.OFF_FOR_THE_ROUTE, "lost": sign_camera_off.LOST["stopSign"]}
  for index, alert in enumerate((critical[0], prompts[0])):
    calm()
    scene.alert = alert
    picture(f"screen_night_alert_{index}")
    assert view._hud_renderer.calm == 0, "an alert didn't bring the picture back"
    scene.alert = None
  calm()
  view._handle_mouse_press(MousePos(view.rect.x + 400, view.rect.y + 700))
  picture("screen_night_tapped")
  assert view._hud_renderer.calm == 0, "a tap didn't bring the picture back"
  setting("WhiskersNightScreen", False)

  # larger text
  setting("WhiskersLargeText", True)
  view.night.reset()
  scene.night = False
  for name, beside in (("screen_large", False), ("screen_large_navigation", True)):
    navigate(beside)
    picture(name)
  params.put_bool("IsMetric", True, block=True)
  ui_state.update_params()
  picture("screen_large_navigation_metric")
  params.put_bool("IsMetric", False, block=True)
  ui_state.update_params()
  navigate(False)

  sizes = {log.SelfdriveState.AlertSize.small: "small", log.SelfdriveState.AlertSize.mid: "mid", log.SelfdriveState.AlertSize.full: "full"}
  longest = {name: max((a for a in alerts if a.alert_size == size), key=lambda a: len(a.alert_text_1) + len(a.alert_text_2))
             for size, name in sizes.items()}
  # every alert, both sizes of text, full width and beside the map; pictures of the longest
  for large in (True, False):
    setting("WhiskersLargeText", large)
    for beside in (False, True):
      navigate(beside)
      shot("alerts_settle", 6, scene.send, False)
      suffix = f"{'large' if large else 'normal'}{'_navigation' if beside else ''}"
      for index, alert in enumerate(alerts):
        scene.alert = alert
        shot(f"alert_{suffix} {alert.alert_text_1.splitlines()[0]} #{index}", 2, scene.send, False)
      for name, alert in longest.items():
        scene.alert = alert
        picture(f"screen_alert_{name}_{suffix}", 4)
      for name, texts in sign_camera.items():
        scene.alert = sign_camera_off.notice(*texts)
        picture(f"screen_alert_sign_camera_{name}_{suffix}", 4)
      scene.alert = None
  navigate(False)
  setting("WhiskersLargeText", False)
