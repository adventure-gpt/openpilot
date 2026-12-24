"""The lab tools with their real models, on the processor, over upstream's public test recording. Downloads about 2 GB, so it only runs when named:

  gh workflow run whiskers-ci.yml -R adventure-gpt/openpilot --ref <branch> -f tests="test_labtools_heavy"

The big driving model has its own module, test_labtools_bigmodel.py. Nothing here comes from comma5k, so its output may be in CI's log.
"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

import numpy as np

from openpilot.tools.lib.logreader import LogReader, save_log
from openpilot.tools.lib.openpilotci import get_url
from openpilot.tools.whiskers.lab import library

WANTED = "test_labtools_heavy" in os.environ.get("TESTS", "").split()
ROUTE, SEGMENT = "98395b7c5b27882e|0000002b--2686b5a2d0", 1  # process_replay's model test: a comma four, a minute of city driving
DRIVE = "0000002b--2686b5a2d0"
ROOT = Path(__file__).parents[3]


def install(*packages: str) -> None:
  subprocess.run(["uv", "pip", "install", "-q", "--python", sys.executable, *packages], check=True)


def fetch(folder: Path, files=("rlog.zst", "fcamera.hevc", "ecamera.hevc")) -> Path:
  target = folder / DRIVE / str(SEGMENT)
  target.mkdir(parents=True, exist_ok=True)
  for name in files:
    urllib.request.urlretrieve(get_url(ROUTE, SEGMENT, name), target / name)
  return target


def tool(module: str, *args) -> str:
  """The command the docs give, run as they give it."""
  done = subprocess.run([sys.executable, "-m", f"openpilot.tools.whiskers.lab.{module}", *map(str, args)], cwd=ROOT, capture_output=True, text=True)
  print(done.stdout, done.stderr[-3000:], sep="\n", flush=True)
  assert done.returncode == 0, f"{module} failed"
  return done.stdout


def show(path: Path) -> None:
  """A picture into CI's log, to be looked at: the workflow keeps no files of ours."""
  print(f"PICTURE {path.name} {base64.b64encode(path.read_bytes()).decode()} END", flush=True)


@unittest.skipUnless(WANTED, "name this module in TESTS: it downloads models")
class TestOnThePublicRecording(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    install("torch", "torchvision", "--index-url", "https://download.pytorch.org/whl/cpu")
    install("onnxruntime", "transformers", "huggingface_hub", "sentencepiece", "protobuf", "pillow")
    cls.folder = Path(tempfile.mkdtemp())
    cls.addClassCleanup(shutil.rmtree, cls.folder, True)
    cls.drives = cls.folder / "drives"
    cls.minute = fetch(cls.drives)
    cls.log = list(LogReader(str(cls.minute / "rlog.zst"), sort_by_time=True))

  def test_1_driver_monitoring_replay(self):
    tool("dm_review", self.drives)
    report = json.loads((self.drives / "dm_review.json").read_text())
    upstream = report["results"]["upstream"]
    assert report["drives"] == 1 and 50 < upstream["hours"] * 3600 < 62, upstream
    # the same minute, with the driver's face mostly hidden by sunglasses, as the model would report it
    changed = []
    for msg in self.log:
      if msg.which() == "driverStateV2":
        copy = msg.as_builder()
        for side in (copy.driverStateV2.leftDriverData, copy.driverStateV2.rightDriverData):
          side.faceProb, side.sunglassesProb = 0.2, 0.95
        msg = copy.as_reader()
      changed.append(msg)
    folder = self.folder / "glasses" / "a--b--0"
    folder.mkdir(parents=True)
    save_log(str(folder / "rlog.zst"), changed)
    tool("dm_review", self.folder / "glasses")
    glasses = json.loads((self.folder / "glasses" / "dm_review.json").read_text())["results"]["upstream"]
    assert glasses["alerts"] > 0 and glasses["list"][0]["reason"] == "glasses", glasses

  def cut(self, name: str, kind: str, moment: float, video: str) -> None:
    """A case as the drive report cuts it: the 20 seconds around a moment, rlog and video."""
    start = self.log[0].logMonoTime
    begin = max(moment - 15.0, 0.0)
    end = min(begin + 20.0, 60.0)
    keep = {"carParams", "deviceState", "initData"}
    messages = [m for m in self.log if begin <= (m.logMonoTime - start) * 1e-9 < end or (m.which() in keep and (m.logMonoTime - start) * 1e-9 < begin)]
    # the once-only messages from before the window are moved up to its start
    first_time = int(start + begin * 1e9)
    for i, m in enumerate(messages):
      if m.logMonoTime < first_time:
        copy = m.as_builder()
        copy.logMonoTime = first_time
        messages[i] = copy.as_reader()
    frames = [m for m in self.log if m.which() == "narrowRoadEncodeIdx"]
    first = sum((m.logMonoTime - start) * 1e-9 < begin for m in frames)
    count = sum(begin <= (m.logMonoTime - start) * 1e-9 < end for m in frames)
    folder = self.folder / "cases" / name
    folder.mkdir(parents=True)
    save_log(str(folder / "rlog.zst"), messages)
    if video == "small":
      sources = (("fcamera.hevc", "qcamera.ts", "526:330"),)
    else:
      sources = (("fcamera.hevc", "fcamera.hevc", None), ("ecamera.hevc", "ecamera.hevc", None))
    for source, target, size in sources:
      select = f"select='between(n,{first},{first + count - 1})'" + (f",scale={size}" if size else "")
      codec = ["-c:v", "libx264", "-pix_fmt", "yuv420p"] if size else ["-c:v", "libx265", "-x265-params", "log-level=error"]
      subprocess.run([library.ffmpeg(), "-v", "error", "-framerate", "20", "-i", str(self.minute / source), "-vf", select, "-fps_mode", "passthrough",
                      *codec, str(folder / target)], check=True)
    (folder / "case.json").write_text(json.dumps({"kind": kind, "moment": round(moment - begin, 2), "driver": kind}))

  def moments(self) -> list[tuple[str, float]]:
    """Two moments at which the driver did something: brake and then whatever else comes."""
    start = self.log[0].logMonoTime
    found: dict[str, float] = {}
    was = {"brake": True, "steer": True, "gas": True}
    for m in self.log:
      if m.which() != "carState":
        continue
      t = (m.logMonoTime - start) * 1e-9
      for kind, pressed in (("brake", m.carState.brakePressed), ("steer", m.carState.steeringPressed), ("gas", m.carState.gasPressed)):
        if pressed and not was[kind] and t > 8 and m.carState.vEgo > 3 and kind not in found:
          found[kind] = t
        was[kind] = pressed
    print("moments in the recording:", found, flush=True)
    out = [(k, found[k]) for k in ("brake", "steer", "gas") if k in found][:2]
    # a minute with less going on still gives two cases to run
    out += [("brake", t) for t in (25.0, 45.0)][:2 - len(out)]
    return out

  def test_2_take_over_suite(self):
    for i, ((kind, moment), video) in enumerate(zip(self.moments(), ("small", "full"), strict=True)):
      self.cut(f"public-{i}-{kind}", kind, moment, video)
    tool("takeover_suite", self.folder / "cases", "--name", "stock")
    results = json.loads((self.folder / "cases" / "results" / "stock.json").read_text())
    assert len(results["results"]) == 2 and not results["failed"], results
    assert all(r["speed_mph"] > 0 for r in results["results"]), results
    out = tool("takeover_suite", self.folder / "cases", "--name", "again", "--compare", self.folder / "cases" / "results" / "stock.json")
    assert "[better]" not in out and "[worse]" not in out, "the same model gives the same answers"

  def sign_picture(self) -> np.ndarray:
    """A real road picture with a stop sign drawn into it, 30 m away."""
    from PIL import Image, ImageDraw, ImageFont
    picture = Image.fromarray(library.picture_at(self.minute / "fcamera.hevc", 30.0).copy())
    from openpilot.tools.whiskers.lab.modelrun import camera_of
    camera = camera_of(self.log).narrow_road
    size = camera.intrinsics[1, 1] * picture.height / camera.height * 0.75 / 30.0
    x, y, r = picture.width * 0.68, picture.height * 0.45, size / 2 / np.cos(np.pi / 8)
    draw = ImageDraw.Draw(picture)
    draw.rectangle((x - size * 0.05, y + size / 2, x + size * 0.05, y + size * 2), fill=(90, 90, 90))
    for scale, color in ((1.0, (235, 235, 235)), (0.9, (180, 20, 30))):
      draw.polygon([(x + scale * r * np.cos(a), y + scale * r * np.sin(a)) for a in np.arange(8) * np.pi / 4 + np.pi / 8], fill=color)
    draw.text((x, y), "STOP", fill=(245, 245, 245), anchor="mm", font=ImageFont.load_default(size=size * 0.32))
    return np.array(picture)

  def test_3_signs(self):
    from openpilot.tools.whiskers.lab import sign_check
    from openpilot.tools.whiskers.lab.modelrun import camera_of
    picture = self.sign_picture()
    (self.folder / "sign.jpg").write_bytes(library.jpeg(picture, 960))
    show(self.folder / "sign.jpg")
    detector = sign_check.Detector("small", yes=True)
    camera = camera_of(self.log).narrow_road
    found = sign_check.detections(picture, detector, camera.intrinsics[1, 1] * picture.shape[0] / camera.height)
    print(found, flush=True)
    signs = [d for d in found if d.label == "stop sign"]
    assert signs and 22 < signs[0].distance < 40, found
    tool("sign_check", self.drives, "--size", "small", "--yes")
    print((self.drives / DRIVE / "signs.json").read_text()[:4000], flush=True)

  def test_4_search(self):
    sign = self.folder / "search" / "0000002c--sign--0"
    sign.mkdir(parents=True)
    picture = self.sign_picture()
    h, w = picture.shape[:2]
    subprocess.run([library.ffmpeg(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", "1", "-i", "-", "-r", "20",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(sign / "qcamera.ts")], input=picture.tobytes() * 3, check=True)
    road = self.folder / "search" / f"{DRIVE}--1"
    road.mkdir(parents=True)
    subprocess.run([library.ffmpeg(), "-v", "error", "-framerate", "20", "-t", "12", "-i", str(self.minute / "fcamera.hevc"), "-vf", "scale=526:330",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(road / "qcamera.ts")], check=True)
    root = self.folder / "search"
    assert "2 minutes indexed, 0 left" in tool("drive_search", "index", root, "--size", "small", "--yes", "--now")
    assert "0 minutes indexed" in tool("drive_search", "index", root, "--size", "small", "--yes", "--now")
    out = tool("drive_search", "search", root, "a red stop sign", "a road with cars", "--size", "small", "--yes")
    first = out.split("a red stop sign:")[1].strip().splitlines()[0]
    assert "0000002c--sign" in first, out
    assert (root / ".whiskers_search" / "search.html").stat().st_size > 10_000

  def test_5_dream_car_paints_a_real_minute(self):
    out = self.folder / "dream"
    tool("dream_car", self.minute, "--start", "20", "--dry-run", "--out", out)
    summary = json.loads((out / "dream_car.json").read_text())
    assert summary["car_at_start_of_dream_m"] > summary["car_at_end_m"] > 3, summary
    show(out / "dream_car.jpg")


if __name__ == "__main__":
  unittest.main()
