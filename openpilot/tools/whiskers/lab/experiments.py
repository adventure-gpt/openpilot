#!/usr/bin/env python3
"""The first experiment of each research idea, staged: nothing runs until you say --start.

  python -m openpilot.tools.whiskers.lab.experiments list
  python -m openpilot.tools.whiskers.lab.experiments rl --dry-run     # what it would do, and whether this computer can
  python -m openpilot.tools.whiskers.lab.experiments rl --start       # one night

rl      (idea 38) comma's openpilot.distill training loop, unchanged, with its own small model
stops   (idea 39) collect the approaches to stops that the lab's other tools flagged; training waits for rl
dream   (idea 44) ten seconds of the world model with a stopped car painted in
hugsim  (idea 45) one ready-made HUGSIM scene, driven in a closed loop
sonata  (idea 48) the learned Sonata inside rl's loop; waits for idea 34 and rl

Each says what the run costs, what it needs, and when to stop. A step that finished is not done again, so a stopped run goes on where it was.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from openpilot.tools.whiskers.lab import library
from openpilot.tools.whiskers.lab.idle import gpu

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]

# the exact versions these commands were read from
DISTILL = ("https://github.com/YassineYousfi/openpilot.distill", "e53db05a0c78d2a75c9f3e66af988d2a0eca941e")
HUGSIM = ("https://github.com/hyzhou404/HUGSIM", "62c690d39fd90020e68a196bd8bcc1c4d4191f2e")
# the one distill's README names
TEACHER = ("https://media.githubusercontent.com/media/commaai/openpilot/084747c75d2cbd23af65ab7a9e770bbd7b98bac9/" +
           "openpilot/selfdrive/modeld/models/big_driving_supercombo.onnx")
RL_SEGMENT = "2333e255f1de1fe83ea5975b24a3cc67"  # rl/env.py's
RL_SEGMENTS = 200
RL_SUPERVISED_STEPS, RL_STEPS = 5000, 200
RL_GAIN = 0.7  # the loss at the end over the loss at the start must be below this


@dataclass
class Step:
  name: str
  command: list[str] = field(default_factory=list)
  cwd: str = ""
  run: Callable[[], None] | None = None  # in place of a command
  env: dict = field(default_factory=dict)
  background: bool = False  # a server: started, waited for, and stopped at the end

  def text(self) -> str:
    return " ".join(self.command) if self.command else f"({self.name})"


@dataclass
class Experiment:
  name: str
  idea: int
  title: str
  disk_gb: float
  gpu_gb: float
  hours: str
  shows: str  # what the first run tells
  stop: str  # the rule
  steps: Callable[[Path], list[Step]]
  gate: Callable[[], str] = lambda: ""  # why it can't start yet


def result_file(name: str) -> Path:
  return library.LAB / "experiments" / name / "result.json"


def passed(name: str) -> bool:
  try:
    return bool(json.loads(result_file(name).read_text()).get("go_on"))
  except (OSError, ValueError):
    return False


def checks(experiment: Experiment, folder: Path, free_gb: float | None = None, card: str | tuple[float, float] | None = "ask",
           card_total: float | None = None) -> list[str]:
  """Why this computer can't run it now. Empty if it can."""
  problems = []
  folder_that_exists = next(p for p in (folder, *folder.parents) if p.exists())
  free = shutil.disk_usage(folder_that_exists).free / 1e9 if free_gb is None else free_gb
  if free < experiment.disk_gb:
    problems.append(f"needs {experiment.disk_gb:.0f} GB free on the lab's disk, there are {free:.0f}")
  if experiment.gpu_gb:
    used = gpu() if card == "ask" else card
    total = card_total if card_total is not None else (gpu_total() if used is not None else None)
    if used is None or total is None:
      problems.append("no NVIDIA graphics card here (nvidia-smi)")
    elif (total - used[1]) / 1000 < experiment.gpu_gb:
      problems.append(f"needs {experiment.gpu_gb:.0f} GB of graphics memory, {(total - used[1]) / 1000:.1f} are free: close what uses it")
  if reason := experiment.gate():
    problems.append(reason)
  return problems


def gpu_total() -> float | None:
  exe = shutil.which("nvidia-smi") or "/usr/lib/wsl/lib/nvidia-smi"
  try:
    return float(subprocess.run([exe, "--query-gpu=memory.total", "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                timeout=20, check=True).stdout.splitlines()[0])
  except (OSError, ValueError, IndexError, subprocess.SubprocessError):
    return None


# *** idea 38 ***

def fetch_comma5k(folder: Path, count: int = RL_SEGMENTS) -> None:
  from huggingface_hub import HfApi, hf_hub_download
  names = HfApi().list_repo_files("commaai/comma5k", repo_type="dataset")
  have = sorted({n.split("/")[1] for n in names if n.startswith("data/") and n.endswith("localizer.safetensors")})
  for segment in [RL_SEGMENT] + [s for s in have if s != RL_SEGMENT][:count - 1]:
    for file in ("fcamera.hevc", "ecamera.hevc", "frame_info.safetensors", "localizer.safetensors"):
      hf_hub_download("commaai/comma5k", f"data/{segment}/{file}", repo_type="dataset", local_dir=folder)


def rl_loss(text: str) -> tuple[float, float] | None:
  """The middle loss of the first and the last fifth of rl.train's steps."""
  losses = [float(m) for m in re.findall(r"step \d+/\d+: loss=([0-9.eE+-]+)", text)]
  if len(losses) < 20:
    return None
  fifth = len(losses) // 5
  return statistics.median(losses[:fifth]), statistics.median(losses[-fifth:])


def rl_decide(folder: Path) -> None:
  found = rl_loss((folder / "rl_train.log").read_text(errors="replace"))
  go_on = found is not None and found[1] < RL_GAIN * found[0]
  library.write_json(folder / "result.json", {"loss_start_end": found, "go_on": go_on})
  if found is None:
    print("fewer than 20 training steps in rl_train.log: no verdict")
  else:
    print(f"loss {found[0]:.4g} -> {found[1]:.4g}: " + ("it learns. Next: put the route model in its place." if go_on else
                                                       "it didn't learn enough in one night. Stop here."))


def rl_steps(folder: Path) -> list[Step]:
  repo = folder / "openpilot.distill"
  uv = ["uv", "run"]

  def teacher():
    target = repo / "models" / "big_driving_supercombo.onnx"
    target.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(TEACHER, target.with_suffix(".partial"))
    target.with_suffix(".partial").replace(target)
  return [
    Step("clone", ["git", "clone", DISTILL[0], str(repo)], str(folder)),
    Step("version", ["git", "checkout", DISTILL[1]], str(repo)),
    Step("environment", ["uv", "sync"], str(repo)),
    Step("world model", [*uv, "hf", "download", "commaai/worldmodel-4B", "model.fp8_nvfp4.torchpackage", "--local-dir", "models"], str(repo)),
    Step("teacher model, 1.8 GB", run=teacher),
    Step(f"{RL_SEGMENTS} comma5k segments", [*uv, "python", "-c",
         f"import sys; sys.path.insert(0, {str(ROOT)!r}); from openpilot.tools.whiskers.lab.experiments import fetch_comma5k; " +
         "from pathlib import Path; fetch_comma5k(Path('.'))"], str(repo)),
    Step("supervised training of its small model", [*uv, "torchrun", "--standalone", "--nproc-per-node=1", "-m", "supervised.train",
         "--steps", str(RL_SUPERVISED_STEPS), "--batch-size", "8", "--workers", "1"], str(repo), env={"WANDB_MODE": "offline"}),
    Step("world model server", [*uv, "python", "-m", "rl.server"], str(repo), background=True),
    Step("closed-loop training", [*uv, "python", "-m", "rl.train", "--model", "outputs/supervised/supercombo.pt", "--steps", str(RL_STEPS)], str(repo)),
    Step("verdict", run=lambda: rl_decide(folder)),
  ]


# *** idea 39 ***

def stop_approaches(root: Path) -> list[dict]:
  """Stops worth learning, from what big_model_check and sign_check wrote next to the drives."""
  out = []
  for path in sorted(root.rglob("big_model.json")):
    data = json.loads(path.read_text())
    out += [{"drive": data["drive"], "t": m["t"], "why": f"big model: {m['kind']}", "score": m["score"]}
            for m in data["moments"] if m["seen_by"] == "big" and m["kind"] in ("stop", "stopped_car")]
  for path in sorted(root.rglob("signs.json")):
    data = json.loads(path.read_text())
    out += [{"drive": data["drive"], "t": a["first"], "why": f"{a['label']}: ignored by the model", "score": 1.0}
            for a in data["approaches"] if a["verdict"] == "ignored by the model"]
  return out


def stops_steps(folder: Path) -> list[Step]:
  def collect():
    found = stop_approaches(library.LAB / "drives")
    library.write_json(folder / "stops.json", {"approaches": found})
    print(f"{len(found)} approaches -> {folder / 'stops.json'}")
    print("Training on them isn't written: it depends on how rl ends up with the route model. Stop here if there are fewer than a few hundred."
          if len(found) < 300 else "Enough to try a small training set.")
  return [Step("collect the approaches", run=collect)]


# *** idea 44 ***

def dream_steps(folder: Path, minute: str = "", start: float = 0.0) -> list[Step]:
  minute = minute or str(library.LAB / "drives" / "<drive>--<minute>")
  return [Step("paint a car in and dream", [sys.executable, "-m", "openpilot.tools.whiskers.lab.dream_car", minute, "--start", str(start),
               "--out", str(folder)], str(ROOT))]


# *** idea 45 ***

def hugsim_config(folder: Path) -> str:
  return "\n".join([f"realcar_path: {folder}/cars", f"model_base: {folder}/scenes", "uniad_path: unused", "vad_path: unused",
                    f"ltf_path: {folder}/client.sh", f"output_dir: {folder}/outputs/", "HD_map:", "  path: unused", "  version: unused", ""])


def pixi_for_new_cards(text: str) -> str:
  """HUGSIM pins torch 2.4 with CUDA 11.8, which has no code for an RTX 50 series card."""
  text = re.sub(r'^torch = .*$', 'torch = { version = "==2.7.1", index = "https://download.pytorch.org/whl/cu128" }', text, flags=re.M)
  return re.sub(r'^torchvision = .*$', 'torchvision = { version = "==0.22.1", index = "https://download.pytorch.org/whl/cu128" }', text, flags=re.M)


def pixi_without_sources(text: str) -> str:
  """The README's first of two installs: everything built from source left out."""
  head, mark, tail = text.partition("# install from source code\n")
  return head + mark + "".join("# " + line if line.strip() and not line.startswith(("#", "[")) else line for line in tail.splitlines(keepends=True))


def hugsim_steps(folder: Path) -> list[Step]:
  repo = folder / "HUGSIM"
  full = folder / "pixi.full.toml"

  def patch():
    text = pixi_for_new_cards((repo / "pixi.toml").read_text())
    full.write_text(text)
    (repo / "pixi.toml").write_text(pixi_without_sources(text))

  def restore():
    shutil.copyfile(full, repo / "pixi.toml")

  def scene():
    from huggingface_hub import hf_hub_download
    archive = hf_hub_download("XDimLab/HUGSIM", "scenes/nuscenes/scene-0383.zip", repo_type="dataset", local_dir=folder / "download")
    shutil.unpack_archive(archive, folder / "scenes")
    (folder / "cars").mkdir(exist_ok=True)
    (folder / "base.yaml").write_text(hugsim_config(folder))
    (folder / "client.sh").write_text(f"cd {repo} && exec pixi run python {HERE / 'hugsim_client.py'} \"$2\"\n")

  return [
    Step("clone", ["git", "clone", "--recursive", HUGSIM[0], str(repo)], str(folder)),
    Step("version", ["git", "checkout", HUGSIM[1]], str(repo)),
    Step("torch for this card, without the source packages", run=patch),
    Step("first install", ["pixi", "install"], str(repo)),
    Step("put the source packages back", run=restore),
    Step("second install, which compiles", ["pixi", "install"], str(repo)),
    Step("the scene, 0.6 GB", run=scene),
    Step("closed loop", ["pixi", "run", "python", "closed_loop.py", "--scenario_path", "configs/benchmark/nuscenes/scene-0383-easy-00.yaml",
         "--base_path", str(folder / "base.yaml"), "--camera_path", "configs/sim/nuscenes_camera.yaml",
         "--kinematic_path", "configs/sim/kinematic.yaml", "--ad", "ltf", "--ad_cuda", "0"], str(repo)),
  ]


# *** idea 48 ***

def sonata_gate() -> str:
  if not passed("rl"):
    return "rl has to work first (idea 38)"
  return "the learned Sonata of idea 34 has to be fitted first; then its step() goes where rl/env.py's Physics is"


EXPERIMENTS = {e.name: e for e in (
  Experiment("rl", 38, "comma's training loop, unchanged, with its own small model", 40, 12,
             "about 10 hours: 1 download, 2 supervised, 7 closed loop (guesses)",
             "whether closed-loop training learns anything on this card", f"stop unless the loss of the last fifth of {RL_STEPS} steps is below " +
             f"{RL_GAIN:.0%} of the first fifth's. It is noisy and one segment, so it only answers whether the machinery works", rl_steps),
  Experiment("stops", 39, "collect approaches to stops the model misses (the training on them isn't written)", 1, 0, "minutes",
             "how many such approaches your drives have", "no training until rl passed, and not with fewer than a few hundred approaches", stops_steps),
  Experiment("dream", 44, "ten seconds of the world model with a stopped car painted in", 6, 8, "about 10 minutes, after a first load of a few",
             "whether the painted car stays in the dream and comes closer", "stop if the dream paints the car away (car_kept_to_the_end is false)",
             dream_steps),
  Experiment("hugsim", 45, "one ready-made HUGSIM scene in a closed loop", 25, 8, "1 to 3 hours, mostly compiling (a guess)",
             "whether HUGSIM runs on this card and what its pictures look like: video.mp4 and eval.json in outputs/",
             "stop if it doesn't compile on this card in an evening; rebuilding your own intersections only after that", hugsim_steps),
  Experiment("sonata", 48, "the learned Sonata inside rl's loop", 40, 12, "a night", "whether a policy trained against the Sonata's weak steering differs",
             "nothing before rl and idea 34 work", lambda folder: [], sonata_gate),
)}


def run(experiment: Experiment, folder: Path, steps: list[Step]) -> None:
  folder.mkdir(parents=True, exist_ok=True)
  done_file = folder / "done.json"
  done = json.loads(done_file.read_text()) if done_file.is_file() else []
  servers = []
  try:
    for step in steps:
      if step.name in done and not step.background:
        continue
      print(f"== {step.name}: {step.text()}", flush=True)
      if step.run:
        step.run()
      elif step.background:
        servers.append(subprocess.Popen(step.command, cwd=step.cwd, env=os.environ | step.env))
        wait_for("http://127.0.0.1:8006/health", servers[-1])
      elif step.name == "closed-loop training":
        with open(folder / "rl_train.log", "w") as log:
          process = subprocess.Popen(step.command, cwd=step.cwd, env=os.environ | step.env, stdout=subprocess.PIPE, text=True)
          for line in process.stdout:
            print(line, end="", flush=True)
            log.write(line)
          if process.wait():
            raise SystemExit(f"{step.name} failed")
      elif subprocess.run(step.command, cwd=step.cwd, env=os.environ | step.env).returncode:
        raise SystemExit(f"{step.name} failed; fix it and start again, what is done stays done")
      if step.name not in done:
        done.append(step.name)
        library.write_json(done_file, done)
  finally:
    for server in servers:
      server.terminate()


def wait_for(url: str, process, minutes: float = 30) -> None:
  for _ in range(int(minutes * 12)):
    if process.poll() is not None:
      raise SystemExit("the server stopped")
    try:
      with urllib.request.urlopen(url, timeout=5):
        return
    except OSError:
      time.sleep(5)
  raise SystemExit("the server didn't come up")


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("experiment", choices=["list", *EXPERIMENTS])
  group = p.add_mutually_exclusive_group()
  group.add_argument("--dry-run", action="store_true", help="only say what would happen (the default)")
  group.add_argument("--start", action="store_true", help="do it")
  p.add_argument("--anyway", action="store_true", help="start although something is in the way")
  p.add_argument("--minute", default="", help="dream: the drive minute to use")
  p.add_argument("--at", type=float, default=0.0, help="dream: seconds into it")
  args = p.parse_args(argv)
  if args.experiment == "list":
    for e in EXPERIMENTS.values():
      print(f"{e.name:7s} idea {e.idea}: {e.title}")
    return 0
  experiment = EXPERIMENTS[args.experiment]
  folder = library.LAB / "experiments" / experiment.name
  steps = experiment.steps(folder, args.minute, args.at) if experiment.name == "dream" else experiment.steps(folder)
  problems = checks(experiment, folder)
  if experiment.name == "dream" and args.start and not args.minute:
    problems.append("say which drive minute: --minute $WHISKERS_LAB/drives/<drive>--<n> --at <seconds>")
  print(f"idea {experiment.idea}: {experiment.title}\nin {folder}")
  print(f"needs {experiment.disk_gb:.0f} GB of disk and {experiment.gpu_gb:.0f} GB of graphics memory, takes {experiment.hours}")
  for i, step in enumerate(steps, 1):
    print(f"  {i}. {step.name}" + (f"\n       {step.text()}" if step.command else ""))
  print(f"the first run shows: {experiment.shows}\nstop rule: {experiment.stop}")
  for problem in problems:
    print(f"not now: {problem}")
  if not args.start:
    print("nothing was started. --start runs it.")
    return 0
  if problems and not args.anyway:
    return 1
  run(experiment, folder, steps)
  return 0


if __name__ == "__main__":
  sys.exit(main())
