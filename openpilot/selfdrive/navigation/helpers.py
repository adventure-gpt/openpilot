import time

MAX_ADVANCE_SECONDS = 1.5


def latest_gps_source(sm) -> str | None:
  """The service with the freshest usable GPS fix, or None."""
  now = time.monotonic()
  sources = [s for s in ('gpsLocation', 'gpsLocationExternal')
             if sm.valid[s] and sm[s].hasFix and 0 <= now - sm.recv_time[s] < 2]
  return max(sources, key=lambda s: sm.logMonoTime[s]) if sources else None


def traveled_since_fix(sm, source: str) -> float:
  """WhiskersPilot: meters driven since the last fix. A 3X's receiver may only give one a second, and the maps the model
  was trained on have no such lag."""
  return max(float(sm[source].speed), 0.0) * min(max(time.monotonic() - sm.recv_time[source], 0.0), MAX_ADVANCE_SECONDS)
