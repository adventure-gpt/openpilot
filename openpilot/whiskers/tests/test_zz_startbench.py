"""Test branch only: starts behind a car on the bench, made-up cars. Fails on purpose, to print"""
import unittest
import numpy as np
from openpilot.common.prefix import OpenpilotPrefix
import openpilot.selfdrive.controls.lib.longitudinal_planner as lp
import openpilot.tools.whiskers.lead_scenarios as ls
from openpilot.whiskers import start_behind
from openpilot.whiskers.tests import zz_m, zz_o
src = open(ls.__file__).read()
for a, b in (('    model.action.desiredAcceleration = float(a + 0.5)\n', '    model.action.desiredAcceleration, model.action.shouldStop = WISH(t)\n'), ('vCruise=float(s.ego * CV.MS_TO_KPH)', 'vCruise=80.')):
  assert src.count(a) == 1
  src = src.replace(a, b)
exec(compile(src, ls.__file__, 'exec'), ls.__dict__)
EARLY = ([-1, -.5, 0, .4, .7, 1.1, 2, 4], [-.1, .1, .5, 1., 1.3, 1.5, 1.8, 1.8])
LATE = ([-1, 0, .5, 1, 2, 3, 4], [-.1, -.05, .1, .4, 1.1, 1.9, 2.])

def go(gap, wish, lead, dur):
  ls.__dict__['WISH'] = wish
  r = ls.simulate(ls.Scenario('', 0., gap, lead, duration=dur), ls.sonata(True), points=True)
  return r, np.array(r.trace, float)

class TestBench(unittest.TestCase):
  def test_bench(self):
    out = []
    with OpenpilotPrefix():
      for name, m in (('before', zz_o), ('go', start_behind), ('go with room', zz_m)):
        lp.StartBehind = m.StartBehind
        V, G, J = [], [], []
        cases = [(p, g, w) for p in (1., 1.5, 2.2) for g in (4.5, 6.) for w in (EARLY, LATE)]
        for p, g, w in cases:
          r, t = go(g, lambda x, w=w: (float(np.interp(x - 2, *w)), x < 1.6), [(0, 0), (2, 0), (2.3, .15 * p), (2.3 + 12 / p, .15 * p + 12)], 7.5)
          V.append([np.interp(s, t[:, 0], t[:, 2]) for s in (3, 4, 5, 6, 7)])
          G.append(np.interp(7, t[:, 0], t[:, 1]))
          J.append(np.abs(t[6:, 4] - t[:-6, 4]).max() / .3)
        out.append(f"{name}: speed 1..5 s after {np.mean(V, 0).round(2)}, early {np.mean(V[::2], 0).round(2)}, gap then {np.mean(G):.1f}, jerk {np.mean(J):.1f}")
        for after in (1., 1.5, 2., 3., 4.):
          for br in (2., 4., 7.):
            R = []
            for p, g, w in cases:
              vc = .15 * p + p * (after - .3)
              l = [(0, 0), (2, 0), (2.3, .15 * p), (2 + after, vc), (2 + after + vc / br, 0), (60, 0)]
              top = float(np.interp(after + .5, *w))
              r, t = go(g, lambda x, w=w, top=top, after=after: (float(np.interp(x - 2, *w)) if x < 2.5 + after else max(top - 3 * (x - 2.5 - after), -3.), x < 1.6 or x > 3.5 + after), l, 15.)
              R.append((r.min_gap, -t[:, 4].min(), float(r.collided)))
            R = np.array(R)
            out.append(f"  {after:.1f}/{br:.0f}: hits {R[:, 2].sum():.0f} gap {R[:, 0].min():.1f} braking most {R[:, 1].max():.2f} mean {R[:, 1].mean():.2f} over 3: {(R[:, 1] > 3).sum()}")
    raise AssertionError("\n" + "\n".join(out))
