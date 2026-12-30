"""What counts as the car ahead below 9 mph when the radar reports objects (WhiskersPilot, setting WhiskersCrawlSeen).

Below 9 mph upstream's radard stops for any object of the radar within 25 m straight ahead, also if the camera sees nothing there, and stays stopped until the
driver presses the gas. In 93 minutes of public drives of Sonatas with this radar, 13 of them below that speed, that happened 24 times while rolling with no
car there for the car's own cruise. 11 of those called for real braking, and 9 times the driver simply drove on: things beside the road, in turns and car parks.

Here such an object counts only if the camera saw it as a car before. That is what the rule is good for: in the last meters behind a car it fills the
picture, and the camera gets unsure of it. In the same drives none of the needless stops is left. What the camera never saw is then as it is without a radar.
"""
from collections.abc import Mapping
from typing import Any

SAME = 2.0, 1.0  # m, m/s: a new object this close to where a car that the camera saw was one frame ago is that car. The radar renumbers them


class CrawlLead:
  def __init__(self):
    self.seen: dict[int, tuple[float, float]] = {}  # objects that were a car for the camera, with distance and speed over ground one frame ago

  def choose(self, v_ego: float, leads: list[dict[str, Any]], tracks: Mapping[int, Any]) -> dict[str, Any]:
    """For radard: its first lead, or the nearest car straight ahead that the camera saw before. leads: both, without upstream's rule. tracks: radard's"""
    before, self.seen = self.seen, {}
    followed = [lead['radarTrackId'] for lead in leads if lead['present'] and lead['radar']]
    gone = [car for n, car in before.items() if n not in tracks]
    for n, t in tracks.items():
      if n in before or n in followed or (t.cnt <= 1 and any(abs(t.dRel - d) < SAME[0] and abs(t.vLead - v) < SAME[1] for d, v in gone)):
        self.seen[n] = (t.dRel, t.vLead)

    near = min((t for n, t in tracks.items() if n in self.seen and t.potential_low_speed_lead(v_ego)), key=lambda t: t.dRel, default=None)
    if near is not None and (not leads[0]['present'] or near.dRel < leads[0]['dRel']):
      return near.get_RadarState()
    return leads[0]
