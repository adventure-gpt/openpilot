import time

MAX_ADVANCE_SECONDS = 1.5
# WhiskersPilot: how old a fix already is when it arrives. The 3X's receiver (gpsLocation) takes this long: at 37 mph the car is 10 m further on. Measured on
# four drives by the speed and the way between its fixes against the wheels': 0.6 to 0.7 s
FIX_AGE = {'gpsLocation': 0.6}


def latest_gps_source(sm) -> str | None:
  """The service with the freshest usable GPS fix, or None."""
  now = time.monotonic()
  sources = [s for s in ('gpsLocation', 'gpsLocationExternal')
             if sm.valid[s] and sm[s].hasFix and 0 <= now - sm.recv_time[s] < 2]
  return max(sources, key=lambda s: sm.logMonoTime[s]) if sources else None


def traveled_since_fix(sm, source: str) -> float:
  """WhiskersPilot: meters driven since the last fix was true. A 3X's receiver may only give one a second, and the maps the model
  was trained on have no such lag."""
  since = min(max(time.monotonic() - sm.recv_time[source], 0.0), MAX_ADVANCE_SECONDS) + FIX_AGE.get(source, 0.0)
  return max(float(sm[source].speed), 0.0) * since
