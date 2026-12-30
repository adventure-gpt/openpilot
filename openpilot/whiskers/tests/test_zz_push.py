"""Test branch only, never to install: how strong a start behind a car may be, with a car that barely moves below 0.5 m/s^2. Fails on purpose, to print"""
import multiprocessing as mp
import unittest
import numpy as np
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.common.constants import CV
import openpilot.selfdrive.controls.lib.longitudinal_planner as lp
import openpilot.tools.whiskers.lead_scenarios as ls
from openpilot.whiskers import start_behind
from openpilot.whiskers.smooth_stops import SmoothStops
from openpilot.whiskers.tests import zz_go, zz_old

src = open(ls.__file__).read()
for a, b in (('    model.action.desiredAcceleration = float(a + 0.5)\n', '    model.action.desiredAcceleration, model.action.shouldStop = WISH(t)\n'),
             ('s.ego * CV.MS_TO_KPH', '20.1 * CV.MS_TO_KPH')):
  assert src.count(a) == 1, a
  src = src.replace(a, b)
exec(compile(src, ls.__file__, 'exec'), ls.__dict__)
usual = ls.Plant.step


def step(self, command, a, v):
  """The Sonata on 0x1a, 0x1d and 0x21: 0.3 s from a standstill, nothing for less than 0.5, and 72% of what is asked below 7 mph"""
  self.asked = (getattr(self, 'asked', []) + [command])[-31:]
  out = usual(self, command, a, v)
  if v < .02 and self.asked[0] < .5 and out > 0:
    return 0.
  return a + (command * .72 - a) * ls.DT_CTRL / self.lag if command > 0 and v < 3. else out


ls.Plant.step = step
EARLY = ([-1, -.5, 0, .4, .7, 1.1, 2, 4], [-.1, .1, .5, 1., 1.3, 1.5, 1.8, 1.8])
LATE = ([-1, 0, .5, 1, 2, 3, 4], [-.1, -.05, .1, .4, 1.1, 1.9, 2.])
CASES = [(p, g, w) for p in (1., 1.5, 2.2) for g in (4.5, 6.) for w in (EARLY, LATE)]
NO = [90., 91.]
VARIANTS = {'before': None, 'go': None, 'gained speed counts': (3.51, NO), 'and 5.5 m': (5.5, NO), 'and ends at 3 m/s': (3.51, [2.5, 3.5]),
            'both': (5.5, [2.5, 3.5]), 'both, 7 m': (7., [2.5, 3.5]), 'both, ends at 2 m/s': (5.5, [1.5, 2.5])}


class Smooth(SmoothStops):
  def update(self, *a):
    return super().update(*a, start_jerk=2.5)


def go(gap, wish, lead, dur):
  ls.__dict__['WISH'] = wish
  r = ls.simulate(ls.Scenario('', 0., gap, lead, duration=dur), ls.sonata(True), points=True, smooth=Smooth())
  return r, np.array(r.trace, float)


def job(name):
  out = []
  with OpenpilotPrefix():
    if VARIANTS[name] is None:
      lp.StartBehind = {'before': zz_old, 'go': zz_go}[name].StartBehind
    else:
      start_behind.EXTRA_ROOM, start_behind.EXTRA_BP = VARIANTS[name]
      lp.StartBehind = start_behind.StartBehind
    V, G = [], []
    for p, g, w in CASES:
      _, t = go(g, lambda x, w=w: (float(np.interp(x - 2, *w)), x < 1.6), [(0, 0), (2, 0), (2.3, .15 * p), (2.3 + 12 / p, .15 * p + 12)], 9.)
      V.append([np.interp(s, t[:, 0], t[:, 2]) * CV.MS_TO_MPH for s in (4, 5, 6, 8)])
      G.append(np.interp(6, t[:, 0], t[:, 1]))
    out.append(f"{name}: mph 2, 3, 4, 6 s after {np.mean(V, 0).round(1)}, least at 4 s {np.min(V, 0)[2]:.1f}, gap at 4 s {np.mean(G):.1f}")
    for after in (1.5, 2.5, 3., 4., 5.):
      for br in (2., 4., 7.):
        R = []
        for p, g, w in CASES:
          vc = .15 * p + p * (after - .3)
          lead = [(0, 0), (2, 0), (2.3, .15 * p), (2 + after, vc), (2 + after + vc / br, 0), (60, 0)]
          top = float(np.interp(after + .5, *w))
          r, t = go(g, lambda x, w=w, top=top, after=after: (float(np.interp(x - 2, *w)) if x < 2.5 + after else max(top - 3 * (x - 2.5 - after), -3.),
                                                            x < 1.6 or x > 3.5 + after), lead, 15.)
          R.append((r.min_gap, -t[:, 4].min(), float(r.collided), t[:, 2].max() * CV.MS_TO_MPH))
        R = np.array(R)
        out.append(f"  stops after {after:.1f} s with {br:.0f}: hits {R[:, 2].sum():.0f} least gap {R[:, 0].min():.1f} braking mean {R[:, 1].mean():.2f} most " +
                   f"{R[:, 1].max():.2f} over 3: {(R[:, 1] > 3).sum()}, over 2.5: {(R[:, 1] > 2.5).sum()}, top {R[:, 3].mean():.1f} mph")
  return "\n".join(out)


class TestPush(unittest.TestCase):
  def test_push(self):
    with mp.get_context('fork').Pool(4) as pool:
      raise AssertionError("\n" + "\n".join(pool.map(job, VARIANTS, chunksize=1)))
