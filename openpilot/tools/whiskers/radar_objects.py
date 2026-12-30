"""The objects that the Sonata's radar reports, out of the raw messages of a recorded drive.

With the setting "Ignore the Radar's Object Reports" WhiskersPilot logs an empty radarTracks. The messages are in the log all the same, on bus 1. This reads
them with the car's real RadarInterface, so the tools see what WhiskersPilot would get without that setting. docs/whiskerspilot/RADAR.md.
"""
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.radar_interface import RADAR_MSG_COUNT, RADAR_START_ADDR
from opendbc.car.hyundai.values import CAR
from opendbc.car.structs import car

BUS = 1
OLD = 0.5  # s without a full set of messages: the radar is off


class RadarObjects:
  def __init__(self):
    CP = interfaces[CAR.HYUNDAI_SONATA].get_non_essential_params(CAR.HYUNDAI_SONATA)
    CP.radarUnavailable = False
    self.interface = interfaces[CAR.HYUNDAI_SONATA].RadarInterface(CP)
    self.last, self.at = car.RadarData(), float("-inf")
    self.sets = 0  # how often all 32 messages were there

  def update(self, message) -> None:
    """message: a can message from the log"""
    frames = [(c.address, bytes(c.dat), c.src) for c in message.can if c.src == BUS and RADAR_START_ADDR <= c.address < RADAR_START_ADDR + RADAR_MSG_COUNT]
    if frames and (data := self.interface.update([(message.logMonoTime, frames)])) is not None:
      data.errors.canError = False  # a gap in the log isn't one in the car
      self.last, self.at = data, message.logMonoTime * 1e-9
      self.sets += 1

  def current(self, now: float) -> car.RadarData:
    """now: seconds of the log's own clock"""
    return self.last if now - self.at < OLD else car.RadarData()

  def there(self, now: float) -> bool:
    """The radar reports, also when it sees nothing"""
    return now - self.at < OLD
