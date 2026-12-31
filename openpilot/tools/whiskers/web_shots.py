#!/usr/bin/env python3
"""Pictures of the pages that the 3X serves to a browser: the phone page with a route and the trip preview, and the health page. Real servers with
made-up data, at the width of a small phone and a usual one, light and dark. Nothing outside this computer is asked. cloud_shots.py does
WhiskersCloud.

  python openpilot/tools/whiskers/web_shots.py out/     # needs Chrome or Chromium, or CHROME=/path/to/one

Fails if a page scrolls sideways, has a script error, or doesn't say what it should.
"""
from __future__ import annotations

import sys
import tempfile
from functools import partial
from pathlib import Path
from unittest.mock import patch

from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.selfdrive.navigation import destinations, trip_preview
from openpilot.tools.whiskers.browser import PHONE, SMALL, Page, chrome, find_browser, phone_page_faults, running, shoot
from openpilot.tools.whiskers.ui_shots import example_trip
from openpilot.whiskers.navweb import NavServer, get_token


def main() -> int:
  out = Path(sys.argv[1] if len(sys.argv) > 1 else "web_shots")
  out.mkdir(parents=True, exist_ok=True)
  program = find_browser()
  if program is None:
    print("no Chrome or Chromium here: set CHROME to one")
    return 2
  failed: list[str] = []

  with OpenpilotPrefix(), tempfile.TemporaryDirectory() as folder, chrome(program) as port:
    params = Params()
    page = Page(port)

    shot = partial(shoot, page, out, failed)

    with running(NavServer(("127.0.0.1", 0), params)) as phone:
      signed_in = f"{phone}/#{get_token(params)}"
      shot("phone_not_paired", phone, "Not connected")
      shot("phone_navigation_off", signed_in, "Where to?")
      for i, name in enumerate(("San Diego Zoo", "A Place with a Name That Goes On and On, Longer than Any Line", "Balboa Park")):
        destinations.set_destination(params, destinations.make_place(32.73 + i / 50, -117.14, name, "2920 Zoo Drive, San Diego, California"))
      destinations.set_favorite(params, "home", destinations.make_place(32.75, -117.17, "Home", ""))
      shot("phone_navigation_off_with_destination", signed_in, "Navigation is turned off on the device")
      params.put_bool("NavigationEnabled", True, block=True)
      trip, _ = example_trip(params, Path(folder))
      with patch.object(trip_preview, "preview", lambda *a, **kw: trip):
        for width, dark in ((SMALL, False), (PHONE, True)):
          params.put_bool("IsOffroad", dark, block=True)  # some settings are only for a parked car
          shot("phone_waiting", signed_in, "The route starts when the car is on", width, dark)
          shot("phone_preview", signed_in.replace("/#", "/?preview#"), "Road Closed on University Ave", width, dark)
          shot("phone_settings", signed_in, "Balboa Park", width, dark, "document.getElementById('settings-box').open = true", "Drives")
          shot("phone_everything_open", signed_in, "Balboa Park", width, dark,
               "document.querySelectorAll('details').forEach(d => { d.open = true; }); " +
               "setTimeout(() => document.querySelectorAll('#settings details').forEach(d => { d.open = true; }), 1000)", "Larger Text While Driving")
          shot("phone_health", f"{phone}/health", "Storage", width, dark)
        page.show(signed_in, PHONE, False)
        page.wait_for("Balboa Park")
        failed.extend(phone_page_faults(page))

  print(f"{len(list(out.glob('*.png')))} pictures in {out}")
  print("\n".join(failed) or "every page fits, without script errors")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
