import os
import queue
import threading
import time
from contextlib import contextmanager
from unittest.mock import patch

from openpilot.whiskers import policy


@contextmanager
def comma_servers():
  """Comma's services as upstream runs them, to keep testing code that this build carries but never starts."""
  with patch.object(policy, "COMMA_SERVERS", True), patch.dict(os.environ, {"WHISKERS_DM": "1"}):
    yield


def goes_onroad(timeout: float = 4.) -> bool:
  """Whether hardwared, run as on a device, starts driving when the car is switched on."""
  from openpilot.cereal import log, messaging
  from openpilot.system.hardware import hardwared

  end = threading.Event()
  with patch.object(hardwared, "PC", False):
    pm, sm = messaging.PubMaster(["pandaStates"]), messaging.SubMaster(["deviceState"])
    thread = threading.Thread(target=hardwared.hardware_thread, args=(end, queue.Queue(maxsize=1)))
    thread.start()
    try:
      deadline = time.monotonic() + timeout
      while time.monotonic() < deadline and not sm["deviceState"].started:
        msg = messaging.new_message("pandaStates", 1, valid=True)
        msg.pandaStates[0].pandaType = log.PandaState.PandaType.tres
        msg.pandaStates[0].ignitionLine = True
        pm.send("pandaStates", msg)
        sm.update(100)
      assert sm.seen["deviceState"], "hardwared didn't run"
      return sm["deviceState"].started
    finally:
      end.set()
      thread.join()
