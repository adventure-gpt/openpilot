"""What modeld sends with every picture, and the short way of working it out"""
import unittest

import numpy as np

from openpilot.cereal import log, messaging
from openpilot.selfdrive.modeld import fill_model_msg as fill
from openpilot.selfdrive.modeld.constants import ModelConstants, Plan

SHAPES = {"plan": (33, 15), "plan_stds": (33, 15), "lane_lines": (4, 33, 2), "lane_lines_stds": (4, 33, 2), "lane_lines_prob": (8,),
          "road_edges": (2, 33, 2), "road_edges_stds": (2, 33, 2), "lead": (3, 6, 4), "lead_stds": (3, 6, 4), "lead_prob": (3,), "desire_state": (8,), "desire_pred": (4, 8), "meta": (55,)}


def output(seed: int) -> dict:
  r = np.random.default_rng(seed)
  out = {name: r.random((1, *shape), dtype=np.float32) for name, shape in SHAPES.items()}
  t = np.array(ModelConstants.T_IDXS)
  # a path like a real one: up to 300 m ahead, some meters to the side, hardly any height
  path = r.uniform(0, 30) * t + r.normal(0, .05, len(t)), r.uniform(-.3, .3) * t**2, r.uniform(-.1, .1) * t
  out["plan"][0, :, Plan.POSITION] = np.stack(path, axis=1)
  return out


class TestModelMessages(unittest.TestCase):
  def test_the_path_is_the_one_that_upstream_works_out(self):
    for seed in range(20):
      net = output(seed)
      model = messaging.new_message("modelV2")
      fill.fill_model_msg(model, net, log.ModelDataV2.Action(), fill.PublishState(), 7, 7, 7, 0.0, 1, 0.04, True)
      sent = messaging.new_message("drivingModelData")
      fill.fill_driving_model_data(sent, model, net)
      upstream = messaging.new_message("drivingModelData")
      position = model.modelV2.position
      fill.fill_xyz_poly(upstream.drivingModelData.path, ModelConstants.POLY_PATH_DEGREE, position.x, position.y, position.z)
      for name in ("xCoefficients", "yCoefficients", "zCoefficients"):
        np.testing.assert_allclose(getattr(sent.drivingModelData.path, name), getattr(upstream.drivingModelData.path, name), rtol=1e-6, atol=1e-6)
      np.testing.assert_allclose(model.modelV2.laneLines[3].x, ModelConstants.X_IDXS, rtol=1e-6)
      self.assertEqual(sent.drivingModelData.frameId, 7)


if __name__ == "__main__":
  unittest.main()
