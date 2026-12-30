"""Planar geometry for routes, and route-relative map pose and progress tracking."""
import numpy as np

METERS_PER_DEGREE = 2 * np.pi * 6371008.8 / 360  # mean Earth radius, as Mapbox measures distances

# Training renders the map on the route rather than at the measured position:
# the ego is projected onto the route, the frame is centered there and headed along the route's tangent.
PROJECTION_WINDOW = (-30.0, 100.0)  # meters around the previous progress to search; a loop cannot capture the ego
SAME_WAY = 75.0  # WhiskersPilot: degrees between the car's heading and the route's, less than that is along it
HEADING_HALF_WINDOW = 50.0  # meters; the heading is the chord of the route this far behind and ahead

# WhiskersPilot: after some seconds without GPS, as in a tunnel, the car is farther on than the window reaches. The progress then ran after it at 100 m a fix,
# and beside a ramp or in a loop it never got there: bends, limits and stops were told for another place, up to kilometers away
LOST = 60.0       # meters from the nearest spot in the window...
FOUND = 25.0      # ...and this close to another part of the route...
LOST_FIXES = 3    # ...for so many fixes in a row: a single odd one changes nothing


def local_meters(points, origin) -> np.ndarray:
  """Equirectangular east/north meters of (longitude, latitude) points around an origin."""
  origin = np.asarray(origin, dtype=np.float64)
  scale = np.array([METERS_PER_DEGREE * np.cos(np.radians(origin[1])), METERS_PER_DEGREE])
  return (np.asarray(points, dtype=np.float64) - origin) * scale


def nearest_segment(starts: np.ndarray, ends: np.ndarray, point) -> tuple[int, float, float]:
  """(index, fraction along it, distance) of the closest spot on the segments, in the inputs' units."""
  ab = ends - starts
  t = np.clip(((point - starts) * ab).sum(axis=1) / np.maximum((ab * ab).sum(axis=1), 1e-12), 0, 1)
  d = np.linalg.norm(starts + t[:, None] * ab - point, axis=1)
  i = int(d.argmin())
  return i, float(t[i]), float(d[i])


def cumulative_distance(route: np.ndarray) -> np.ndarray:
  """Meters along [(longitude, latitude), ...]."""
  (lon1, lat1), (lon2, lat2) = route[:-1].T, route[1:].T
  steps = np.hypot((lon2 - lon1) * np.cos(np.radians((lat1 + lat2) / 2)), lat2 - lat1) * METERS_PER_DEGREE
  return np.r_[0.0, np.cumsum(steps)]


def along_path(path: np.ndarray, point) -> tuple[float, float]:
  """(meters along a (longitude, latitude) path to a point, and the point's distance from the path):
  the path up to the start of the nearest segment, then straight to the point."""
  local, p = local_meters(path, path[0]), local_meters(point, path[0])
  segment, _, lateral = nearest_segment(local[:-1], local[1:], p)
  return float(cumulative_distance(path)[segment] + np.linalg.norm(local_meters(point, path[segment]))), lateral


def projected(path: np.ndarray, point) -> tuple[float, float, float, float]:
  """(meters along the path to the spot nearest to a point, meters from there to the path's end, the point's distance from it, the path's compass heading
  there). Unlike along_path it never goes past the end."""
  local, p = local_meters(path, path[0]), local_meters(point, path[0])
  segment, part, lateral = nearest_segment(local[:-1], local[1:], p)
  distance = cumulative_distance(path)
  along = float(distance[segment] + part * (distance[segment + 1] - distance[segment]))
  east, north = local[segment + 1] - local[segment]
  return along, float(distance[-1]) - along, lateral, float(np.degrees(np.arctan2(east, north)))


def apart(a: float, b: float) -> float:
  """Degrees between two headings, 0 to 180."""
  return abs((a - b + 180.0) % 360.0 - 180.0)


class RouteTracker:
  """Progress of the ego along a route, in meters, and the map pose at that progress."""

  def __init__(self, route: np.ndarray, heading_half_window: float = HEADING_HALF_WINDOW):
    self.route = np.asarray(route, dtype=np.float64).reshape((-1, 2))
    self.path = local_meters(self.route, self.route[0])
    self.distance = cumulative_distance(self.route)
    self.heading_half_window = float(heading_half_window)
    self.progress = -np.inf  # the first fix may land anywhere on the route
    self.lost = 0  # fixes in a row

  def project(self, longitude: float, latitude: float) -> float:
    """Advance to the nearest spot on the route within the window ahead of the previous progress."""
    near = np.flatnonzero((self.distance[1:] >= self.progress + PROJECTION_WINDOW[0]) & (self.distance[:-1] <= self.progress + PROJECTION_WINDOW[1]))
    if not len(near):  # only before the first fix, when the progress is still -inf
      near = np.arange(len(self.path) - 1)
    point = local_meters([longitude, latitude], self.route[0])
    segment, along, aside = nearest_segment(self.path[near], self.path[near + 1], point)
    segment = near[segment]
    self.lost = self.lost + 1 if aside > LOST else 0
    if self.lost >= LOST_FIXES and (found := self._elsewhere(point)) is not None:
      self.lost, self.progress = 0, found
      return self.progress
    self.progress = max(self.progress, self.distance[segment] + along * (self.distance[segment + 1] - self.distance[segment]))
    return self.progress

  def _elsewhere(self, point: np.ndarray) -> float | None:
    """WhiskersPilot: the progress where the route passes this point, or None if it doesn't. Where it does so twice, the next time from here on"""
    ab = self.path[1:] - self.path[:-1]
    t = np.clip(((point - self.path[:-1]) * ab).sum(axis=1) / np.maximum((ab * ab).sum(axis=1), 1e-12), 0, 1)
    close = np.linalg.norm(self.path[:-1] + t[:, None] * ab - point, axis=1) <= FOUND
    passes = self.distance[:-1][close] + t[close] * np.diff(self.distance)[close]
    if not len(passes):
      return None
    ahead = passes[passes >= self.progress]
    return float(ahead.min() if len(ahead) else passes.max())

  def distance_from(self, longitude: float, latitude: float) -> float:
    """WhiskersPilot: meters from a point to the closest spot anywhere on the route."""
    return nearest_segment(self.path[:-1], self.path[1:], local_meters([longitude, latitude], self.route[0]))[2]

  def find(self, longitude: float, latitude: float, heading: float, within: float) -> bool:
    """WhiskersPilot: the progress after a time without GPS or beside the route, where project() has lost it: the first place ahead of the last one where
    the route passes within so many meters in the car's direction, otherwise the last one behind it. False if there is none, and nothing changes."""
    point = local_meters([longitude, latitude], self.route[0])
    starts, along = self.path[:-1], np.diff(self.path, axis=0)
    length = np.linalg.norm(along, axis=1)
    part = np.clip(((point - starts) * along).sum(axis=1) / np.maximum(length ** 2, 1e-12), 0.0, 1.0)
    off = np.linalg.norm(starts + part[:, None] * along - point, axis=1)
    course = np.degrees(np.arctan2(along[:, 0], along[:, 1]))
    fits = np.flatnonzero((off <= within) & (length > 0.0) & (np.abs((course - heading + 180.0) % 360.0 - 180.0) < SAME_WAY))
    if not len(fits):
      return False
    at = self.distance[:-1] + part * np.diff(self.distance)
    passes = np.split(fits, np.flatnonzero(np.diff(at[fits]) > 2 * within) + 1)  # the route may come by more than once
    ahead = [p for p in passes if at[p[-1]] >= self.progress + PROJECTION_WINDOW[0]]
    nearest = ahead[0] if ahead else passes[-1]
    self.progress = float(at[nearest[off[nearest].argmin()]])
    return True

  def pose(self, progress: float) -> tuple[float, float, float]:
    """(longitude, latitude, bearing) on the route at a progress, headed along the +-window chord."""
    w = self.heading_half_window
    ends = np.clip([progress - w, progress, progress + w], 0, self.distance[-1])
    (lon0, lon, lon1), (lat0, lat, lat1) = (np.interp(ends, self.distance, self.route[:, axis]) for axis in (0, 1))
    bearing = np.degrees(np.arctan2((lon1 - lon0) * np.cos(np.radians(lat0)), lat1 - lat0)) % 360
    return float(lon), float(lat), float(bearing)

  def snap(self, longitude: float, latitude: float) -> tuple[float, float, float]:
    return self.pose(self.project(longitude, latitude))
