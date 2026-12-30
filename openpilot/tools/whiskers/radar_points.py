#!/usr/bin/env python3
"""The setting that makes the Sonata's radar report the objects it sees: ask for it, and change it with a way back.

From the PC. It only reads, and changes nothing in the car:
  python openpilot/tools/whiskers/radar_points.py ask        WhiskersPilot reads the setting the next time the car is started
  python openpilot/tools/whiskers/radar_points.py answer     what the radar said

On the 3X over SSH, parked, ignition on, engine off, WhiskersPilot stopped. THESE CHANGE THE RADAR, and the change stays in the car:
  python openpilot/tools/whiskers/radar_points.py on --change-my-radar
  python openpilot/tools/whiskers/radar_points.py restore --change-my-radar

NEVER TRIED ON A CAR. The radar also does the factory's emergency braking, and nobody knows for sure that this setting leaves it alone. What speaks for
it: public drives of Sonatas with the setting on, whose radar says that its emergency braking is on and without a fault. docs/whiskerspilot/RADAR.md.

Why not upstream's script (tools/scripts/car/hyundai_enable_radar_points.py): that one writes first and checks afterwards, and its way back is the
value from its list, not the one that was there. Here nothing is written unless the radar is on upstream's list, has the factory value, and
radar_read.py has saved its original values. The new value is read back, and if it isn't what was asked for, the original is written again.

on also turns on the setting "Ignore the Radar's Object Reports", before it writes: WhiskersPilot records the reports and drives as before, until that
setting is turned off.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ORIGINAL = Path("/data/radar_settings.json")  # written by radar_read.py, which never replaces it
WHL_SPD11 = 0x386
READ_BACK_TRIES, READ_BACK_PAUSE = 10, 0.5  # s
ENGINE_SPEED = {0x316: 2, 0x366: 1}  # EMS11, and EMS_366 on the 2020 Sonata, which has no EMS11: the byte where it starts


class Refused(Exception):
  pass


def judge_text(found: dict[str, str]) -> str:
  from openpilot.tools.whiskers.radar_read import judge
  return judge(found)[1]


def standing(messages: list[tuple[int, bytes, int]]) -> None:
  """Refuses unless the car says that it stands, with the engine off"""
  wheels = [int.from_bytes(dat[i:i + 2], "little") & 0x3FFF for addr, dat, bus in messages if addr == WHL_SPD11 and bus == 0 for i in range(0, 8, 2)]
  engine = [int.from_bytes(dat[ENGINE_SPEED[addr]:ENGINE_SPEED[addr] + 2], "little") for addr, dat, bus in messages if addr in ENGINE_SPEED and bus == 0]
  if not wheels or not engine:
    raise Refused("the car is silent. Turn the ignition on, with the engine off")
  if any(wheels):
    raise Refused("the car moves")
  if any(engine):
    raise Refused("the engine runs. Turn it off, and the ignition back on")


def change(uds, action: str, original: dict[str, str]) -> str:
  """on, or restore. uds: the radar's UdsClient. original: what radar_read.py saved. Returns what to tell, or raises Refused with nothing changed"""
  from openpilot.tools.whiskers.radar_read import FIRMWARE, POINTS, SESSION, judge, known_radars
  firmware_id, points_id = int(FIRMWARE, 16), int(POINTS, 16)
  if FIRMWARE not in original or POINTS not in original:
    raise Refused("the saved original values aren't complete. Run radar_read.py first")
  try:
    uds.diagnostic_session_control(SESSION)
  except Exception as e:  # just after the car is switched off its messages go on, and the radar has no power
    raise Refused(f"the radar doesn't answer ({e}). Is the ignition on?") from e
  now = {name: bytes(uds.read_data_by_identifier(i)).hex() for name, i in ((FIRMWARE, firmware_id), (POINTS, points_id))}
  if now[FIRMWARE] != original[FIRMWARE]:
    raise Refused("this isn't the radar that the saved values are from")

  if action == "on":
    allowed, why = judge(now)
    if not allowed:
      raise Refused(why)
    if now[POINTS] != original[POINTS]:
      raise Refused(f"it was {original[POINTS]} when radar_read.py saved it and is {now[POINTS]} now")
    wanted = known_radars()[bytes.fromhex(now[FIRMWARE])].tracks_enabled
  else:
    wanted = bytes.fromhex(original[POINTS])
    if now[POINTS] == original[POINTS]:
      return f"nothing to do: the radar has its original value {now[POINTS]}"

  def write(value: bytes) -> str:
    """What the radar has afterwards. An error in the answer doesn't mean that nothing was written"""
    error = ""
    try:
      uds.write_data_by_identifier(points_id, value)
    except Exception as e:
      error = f" ({e})"
    # it doesn't answer while it stores the value: seen in the car on 2026-12-30, when it had taken the write and the first read timed out
    for _ in range(READ_BACK_TRIES):
      time.sleep(READ_BACK_PAUSE)
      try:
        uds.diagnostic_session_control(SESSION)
        return bytes(uds.read_data_by_identifier(points_id)).hex()
      except Exception as e:
        why = e
    return f"unknown: {why}{error}"

  after = write(wanted)
  if after == wanted.hex():
    return f"done: {now[POINTS]} -> {after}. Turn the ignition off for a minute, start the car, and look for warnings on the dash. " + \
           "On the next drive aeb_check.py says whether emergency braking is on and objects are reported"
  back = write(bytes.fromhex(now[POINTS]))
  if back == now[POINTS]:
    raise Refused(f"the radar didn't take it (it had {after} afterwards). The value from before is back: {back}")
  raise SystemExit(f"PROBLEM: the radar had {after} after the change and {back} after changing it back to {now[POINTS]}. " +
                   "Don't drive on its emergency braking. Turn the ignition off and on, and run radar_points.py restore")


def on_the_car(action: str, bus: int) -> int:
  if subprocess.run(["pidof", "pandad"], capture_output=True).returncode == 0:
    raise Refused("WhiskersPilot is running. Stop it first: tmux kill-session -t comma")
  if not ORIGINAL.is_file():
    raise Refused("run radar_read.py first: it saves the radar's original values")
  from opendbc.car.structs import CarParams
  from opendbc.car.uds import UdsClient
  from openpilot.common.params import Params
  from openpilot.whiskers.radar_setting import IGNORE
  from panda import Panda
  with Panda() as panda:
    panda.set_safety_mode(CarParams.SafetyModel.elm327)
    panda.can_clear(0xFFFF)
    time.sleep(0.5)
    standing([(m[0], bytes(m[1]), m[2]) for m in panda.can_recv()])
    if action == "on":
      Params().put_bool(IGNORE, True, block=True)
    print(change(UdsClient(panda, 0x7D0, bus=bus, timeout=0.5), action, json.loads(ORIGINAL.read_text())["found"]))
  return 0


def ask_or_answer(action: str) -> int:
  """On the 3X"""
  from openpilot.common.params import Params
  from openpilot.whiskers.radar_setting import ANSWER, ASK
  params = Params()
  if action == "ask":
    params.put_bool(ASK, True, block=True)
    print("WhiskersPilot will ask the radar the next time the car is started. Then: radar_points.py answer")
    return 0
  answer = params.get(ANSWER)
  if answer is None or params.get_bool(ASK):
    print("no answer yet: start the car once" if params.get_bool(ASK) else "it was never asked: radar_points.py ask")
    return 1
  print(f"asked {answer['at']}: {answer.get('why') or answer['found']}")
  if "found" in answer:
    print(judge_text(answer["found"]))
  return 0


def on_the_3x(action: str, host: str | None) -> int:
  """The same, from the PC"""
  import runpy
  tool = runpy.run_path(str(Path(__file__).with_name("device.py")))  # needs nothing of openpilot on the PC
  device = tool["connect"](argparse.Namespace(host=host, port=22, key=None))
  remote = "cd /data/openpilot && PYTHONPATH=/data/openpilot /usr/local/venv/bin/python openpilot/tools/whiskers/radar_points.py " + action
  return subprocess.run(device.command(remote), stdin=subprocess.DEVNULL).returncode


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("action", choices=("ask", "answer", "on", "restore"))
  parser.add_argument("--host", help="address of the 3X, as for device.py")
  parser.add_argument("--bus", type=int, default=0, help="2 when the radar was moved to the camera side of the harness")
  parser.add_argument("--change-my-radar", action="store_true", help="needed for on and restore")
  args = parser.parse_args()
  if args.action in ("ask", "answer"):
    return ask_or_answer(args.action) if Path("/data/openpilot").is_dir() else on_the_3x(args.action, args.host)
  if not args.change_my_radar:
    parser.error("this changes a setting in the car's radar, which also does its emergency braking. Read the top of this file, then add --change-my-radar")
  try:
    return on_the_car(args.action, args.bus)
  except Refused as e:
    print(f"Nothing was changed: {e}")
    return 1


if __name__ == "__main__":
  sys.exit(main())
