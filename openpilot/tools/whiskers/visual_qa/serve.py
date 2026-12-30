#!/usr/bin/env python3
# ruff: noqa: E501
"""A whole WhiskersCloud with made-up drives on this computer, for looking at it: the server of any checkout, the PC's archive, links, formats, and an empty one.
Everything a page can get into is one request away on the control port, so that a browser can be shown it.

  python serve.py CHECKOUT FOLDER [--port 9443]

  9443  https://whiskers-cloud.example  (Chrome: --host-resolver-rules)     9444  the same data at https://localhost:9444, for browsers without such rules
  9445  an empty one at https://localhost:9445                              9440  control: /down /up /pc-off /pc-refuses /pc-on /slow?path= /expire?id= /fail?what= /update /pages?path= /state

Runs on Windows without a built openpilot. The sign-in here is made up, and is worth nothing anywhere else.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import shutil
import ssl
import subprocess
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

LONG = "The long way home from the coast with a stop at the hardware store and then the scenic road"  # 90 characters


def stand_ins(checkout: Path) -> None:
  """What the made-up drives import, and what only a built openpilot has."""
  ffmpeg = shutil.which("ffmpeg")
  assert ffmpeg, "needs ffmpeg"
  sys.path.insert(0, str(checkout))
  if "ffmpeg" not in sys.modules:
    module = types.ModuleType("ffmpeg")
    module.BIN_DIR = str(Path(ffmpeg).parent)
    sys.modules["ffmpeg"] = module
  hw = types.ModuleType("openpilot.common.hardware.hw")
  hw.Paths = type("Paths", (), {"log_root": staticmethod(lambda: str(checkout / "none"))})
  hardware = types.ModuleType("openpilot.common.hardware")
  hardware.PC, hardware.hw = True, hw
  sys.modules.update({"openpilot.common.hardware": hardware, "openpilot.common.hardware.hw": hw})


def make_film(folder: Path, videos: Path, record) -> Path:
  """Two minutes with three cameras that can be told apart, and with sound that comes and goes."""
  if folder.is_dir():
    return folder
  new = folder.with_name("film-new")
  shutil.rmtree(new, ignore_errors=True)

  def run(*arguments: str) -> None:
    subprocess.run([str(shutil.which("ffmpeg")), "-v", "error", "-y", *arguments], check=True)
  for minute, seconds in ((0, 60), (1, 30)):
    for view, look in (("road", "dusk"), ("wide", "day"), ("cabin", "night")):
      source = ["-stream_loop", "-1", "-i", str(videos / f"{look}.ts")]
      encode = ["-t", str(seconds), "-c:v", "libx264", "-preset", "veryfast", "-bf", "0", "-sc_threshold", "0", "-r", "20", "-threads", "2"]
      copy = new / "view" / str(minute) / f"{view}.hd.h264"
      copy.parent.mkdir(parents=True, exist_ok=True)
      run(*source, "-an", *encode, "-g", "60", "-f", "h264", str(copy))
      if view != "road":
        shutil.copyfile(copy, copy.with_name(f"{view}.sd.h264"))
        continue
      small = new / "files" / str(minute) / "qcamera.ts"
      small.parent.mkdir(parents=True, exist_ok=True)
      talk = "0.6*sin(2*PI*(180+60*sin(t*3))*t)*abs(sin(t*2.1))*between(mod(t,18),2,13)"
      run(*source, "-f", "lavfi", "-i", f"aevalsrc='{talk}':s=16000:d={seconds}", "-map", "0:v", "-map", "1:a", *encode, "-g", "15", "-c:a", "aac", "-b:a", "32k",
          "-output_ts_offset", str(60 * minute + 5), "-muxdelay", "0", "-muxpreload", "0", "-f", "mpegts", str(small))
  (new / "files" / "record.json").write_text(json.dumps({**record("film"), "seconds": 90}))
  new.rename(folder)
  return folder


def put_film(film: Path, drive: str, title: str, minutes: int, ago: float, data, store, disk: Path | None) -> None:
  """Into the cloud, and into the archive on the PC."""
  import hashlib
  place = data.drives / drive
  for minute in range(minutes):
    for part in ("view", "files"):
      shutil.copytree(film / part / ("1" if minute == minutes - 1 else "0"), place / part / str(minute))
  about = json.loads((film / "files" / "record.json").read_text())
  seconds = 60 * minutes - 30
  about.update(drive=drive, seconds=seconds, summary={"seconds": seconds, "meters": 800 * minutes, "engagedMeters": 700 * minutes, "stops": 1})
  (place / "files" / "record.json").write_text(json.dumps(about))
  rels = [p.relative_to(place / "files").as_posix() for p in (place / "files").rglob("*") if p.is_file()]
  files = {rel: {"size": (place / "files" / rel).stat().st_size, "sha256": ""} for rel in rels}
  store.write_json(place / "meta.json", {"time": time.time() - ago, "title": title, "files": files,  # noqa: TID251
                                         "durations": {str(m): 60.0 if m < minutes - 1 else 30.0 for m in range(minutes)}})
  if disk is not None:
    shutil.copytree(place, disk / drive, ignore=shutil.ignore_patterns("meta.json"))
    hashes = {p.relative_to(place).as_posix().replace("files/", "", 1): hashlib.sha256(p.read_bytes()).hexdigest() for p in place.rglob("*") if p.is_file()}
    (disk / drive / "sha256.json").write_text(json.dumps(hashes))


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("checkout", type=Path)
  parser.add_argument("folder", type=Path)
  parser.add_argument("--port", type=int, default=9443)
  args = parser.parse_args()
  stand_ins(args.checkout.resolve())
  folder: Path = args.folder.resolve()
  folder.mkdir(parents=True, exist_ok=True)

  from openpilot.tools.whiskers import cloud_shots as shots
  from openpilot.tools.whiskers.cloud import account, server, store
  shots_folder = folder.parent / "videos"
  videos = shots.make_videos(shots_folder)
  data_folder = folder / "data"
  shutil.rmtree(data_folder, ignore_errors=True)  # made by this script, and only that
  (data_folder / "cloud").mkdir(parents=True)

  data = store.Store(data_folder / "cloud", store.GB, 0)
  filling = shots.private_server(data)
  threading.Thread(target=filling.serve_forever, daemon=True).start()
  shots.fill_cloud(filling, videos)
  shots.fill_archive(data_folder / "disk", videos)
  film = make_film(folder.parent / "film", shots_folder, shots.record)
  put_film(film, "0000000b--dddddddddd", "Coffee run", 2, 7200, data, store, data_folder / "disk")
  put_film(film, "0000000c--cccccccccc", LONG, 12, 90000, data, store, None)
  pc = shots.the_pc(data_folder, data)
  pc_port = pc.server_address[1]

  key, certificate = folder / "key.pem", folder / "certificate.pem"
  if not certificate.exists():
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "30", "-subj", f"/CN={shots.HOST}",
                    "-addext", f"subjectAltName=DNS:{shots.HOST},DNS:localhost", "-keyout", str(key), "-out", str(certificate)],
                   check=True, capture_output=True, env={**__import__("os").environ, "MSYS_NO_PATHCONV": "1"})
  context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
  context.load_cert_chain(certificate, key)
  state = {"down": False, "slow": "", "fail": ""}

  class Door(server.PublicServer):
    quiet = True

    def process_request(self, request, client_address):
      if state["down"]:
        return self.shutdown_request(request)
      return super().process_request(request, client_address)

  def door(port: int, host: str, place: Path, kept: store.Store, inside=None):
    owner = account.Account(place)
    if "password" not in owner.load():
      owner.set_password(shots.PASSWORD, shots.OWNER)
    web = Door(port, kept, {"device": shots.DEVICE, "viewer": shots.VIEWER}, host, owner, *([inside] if inside is not None else []))

    class Handler(web.RequestHandlerClass):
      def answer_or_fail(self, method):
        path = urlsplit(self.path).path
        if state["slow"] and state["slow"] in path:
          time.sleep(6)
        if state["fail"] and state["fail"] in path:
          body = b'{"error": "The disk is full, so this could not be saved."}'
          self.send_response(507)
          self.send_header("Content-Type", "application/json")
          self.send_header("Content-Length", str(len(body)))
          self.end_headers()
          self.wfile.write(body)
          self.close_connection = True
          return
        getattr(super(), method)()

      def do_GET(self):
        self.answer_or_fail("do_GET")

      def do_POST(self):
        self.answer_or_fail("do_POST")
    web.RequestHandlerClass = Handler
    web.socket = context.wrap_socket(web.socket, server_side=True, do_handshake_on_connect=False)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    return web

  inside = filling if "inside" in server.PublicServer.__init__.__code__.co_varnames else None
  first = door(args.port, shots.HOST, data_folder / "cloud", data, inside)
  second = door(args.port + 1, f"localhost:{args.port + 1}", data_folder / "cloud", data, inside)
  if inside is not None:
    first.site = second.site = f"https://{shots.HOST}"
  (data_folder / "empty").mkdir()
  empty = door(args.port + 2, f"localhost:{args.port + 2}", data_folder / "empty", store.Store(data_folder / "empty", store.GB, 0))
  if hasattr(first, "shares"):  # what works on links runs beside the server
    for web in (first, empty):
      threading.Thread(target=web.shares.run, args=(threading.Event(),), daemon=True).start()

  running = {"pc": pc}

  class Control(BaseHTTPRequestHandler):
    def do_GET(self):
      url = urlsplit(self.path)
      q = {k: v[0] for k, v in parse_qs(url.query).items()}
      match url.path:
        case "/down":
          state["down"] = True
        case "/up":
          state.update(down=False, slow="", fail="")
        case "/slow":
          state["slow"] = q.get("path", "")
        case "/fail":
          state["fail"] = q.get("path", "")
        case "/pc-off" | "/pc-refuses":
          with contextlib.suppress(Exception):
            running["pc"].end()
          if url.path == "/pc-off":  # as a PC that is asleep: no answer at all
            from openpilot.tools.whiskers.cloud import desktop
            first.desktop.__dict__["open"] = second.desktop.__dict__["open"] = lambda *a, **k: (_ for _ in ()).throw(desktop.Away("off"))
        case "/pc-on":
          for web in (first, second):
            web.desktop.__dict__.pop("open", None)
          with contextlib.suppress(Exception):
            running["pc"].end()
          running["pc"] = shots.the_pc(data_folder, data, pc_port)
        case "/update":  # as after a deploy: the files say that they are a newer version
          first.web_version = second.web_version = f"{int(time.time()):012d}"  # noqa: TID251
        case "/pages":  # a real deploy: another version's page files under the same server and account. What the server itself does stays the same
          server.WEB = Path(q["path"])
          first.web_version = second.web_version = server.web_version()
        case "/expire":  # as if its time were over
          for name, share in first.shares.shares.items():
            if q.get("id") in (name, share["token"]):
              share["expires"] = time.time() - 5  # noqa: TID251
      body = json.dumps({**state, "shares": {n: s["token"] for n, s in getattr(getattr(first, "shares", None), "shares", {}).items()}}).encode()
      self.send_response(200)
      self.send_header("Content-Length", str(len(body)))
      self.end_headers()
      self.wfile.write(body)

    def log_message(self, *args):
      pass

  print("ready", flush=True)
  ThreadingHTTPServer(("127.0.0.1", args.port - 3), Control).serve_forever()


if __name__ == "__main__":
  main()
