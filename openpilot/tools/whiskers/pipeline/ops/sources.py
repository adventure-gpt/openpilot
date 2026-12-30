"""Reads what agents are doing from the files they leave: Claude's jobs, live sessions, transcripts, task lists and plans, and DSH's sessions.

Only reads. Those files also hold sign-ins of the programs themselves, so every field that leaves here is named here, and every text goes through redact.py.
Transcripts can be gigabytes: the overview reads their ends, the viewer a page at a time. What a person typed is looked through for passwords first, in the
background, and until that is done only a session's name is shown. Where such a line was is remembered on disk, never what it said.
"""

from __future__ import annotations

import contextlib
import ctypes
import io
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.ops.redact import Redactor

TAIL = 400_000
PAGE = 300_000  # bytes of a transcript for one page of the viewer
LONGEST = 6000  # characters of one entry
RECENT_DAYS = 7
ASKING = 2 * 86400  # a question or failure older than this is history, not an alarm
MOST = 60  # older transcripts in the list
MOST_DSH = 30
# this project's folders: WhiskersPilot and WhiskersPilot-anything, as a path or as Claude writes one in the name of a folder
OURS = re.compile(r"(?:^|[\\/]|-Documents-)WhiskersPilot(?=$|[\\/-])")
REPO = Path(os.environ.get("AGENTS_REPO") or hosts.REPO)  # the page runs from a copy of its own (keeper.py); this is where the branches are
CHOSEN = hosts.CONFIG / "agents-page.json"  # {"dsh": [ids]}: DSH's sessions all share one folder, so a person says which are about this project
ENOUGH = 40  # entries on a page of the viewer, if a few pages of the file have as many
AT_ONCE = 20_000_000  # bytes to look through while somebody waits for the list
SPEED = 150_000_000  # bytes a second in the background: a game may be running
SEARCHED = 400_000_000  # bytes from the end of one transcript
ID = re.compile(r"(claude|dsh):([A-Za-z0-9-]{8,60})(?:/(agent-[A-Za-z0-9-]{1,60}))?")
NOISE = re.compile(r"<(system-reminder|local-command-caveat|command-[a-z]+)(?: [^>]*)?>.*?</\1(?: [^>]*)?>", re.S)
OWN_NOTES = {"time-context", "agent-instructions", "runtime-context", "skill-catalog", "repeat-tool-reminder"}  # what DSH tells its model each turn
LIMIT = re.compile(r"\W*(?:API Error: *)?(?:rate.?limited\b|You've hit your\b|You have used your\b|Credit balance is too low|(?:402|429)\b)", re.I)
# Bryan, 2026-12-30: the lead answers what it can. A question is his only when the session says so, "Needs you: ...", for
# what only he can do (his card, something at the car). A guess from words like "buy" or "which" showed him questions
# that only needed the lead's yes. In this project "the lead" is also the car ahead.
FOR_BRYAN = re.compile(r"\b(?:needs? (?:you|bryan)|for bryan|(?:bryan|you)[- ]only)\b", re.I)
FOR_THE_LEAD = re.compile(r"\b(?:needs? (?:the )?(?:assistant|lead)|for the (?:assistant|lead)|(?:assistant|lead)[- ]only)\b(?! (?:car|vehicle)\b)", re.I)
RESETS = re.compile(r"resets (?:([A-Z][a-z]{2}) (\d{1,2}),? (?:at )?)?(\d{1,2})(?::(\d\d))? ?([ap])m(?: \(([\w/+-]+)\))?")
UNTIL = re.compile(r"until (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)")
MONTHS = "JanFebMarAprMayJunJulAugSepOctNovDec"
URL = re.compile(r"https://(?:github\.com|claude\.ai)/[\w./%-]+")


def seconds(value) -> float:
  """A time as Claude or DSH writes it: ISO text, or milliseconds."""
  if isinstance(value, (int, float)):
    return value / 1000
  try:
    return datetime.fromisoformat(str(value)).timestamp()
  except ValueError:
    return 0.0


def read_json(path: Path) -> dict:
  try:
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else {}
  except (OSError, ValueError):  # being written right now, or gone
    return {}


def listing(folder: Path) -> list[os.DirEntry]:
  try:
    with os.scandir(folder) as entries:
      return list(entries)
  except OSError:  # not there, or gone
    return []


def alive(pid) -> bool:
  if not isinstance(pid, int) or pid <= 0:
    return False
  if sys.platform != "win32":
    return Path(f"/proc/{pid}").exists()
  kernel = ctypes.windll.kernel32  # os.kill(pid, 0) would end the process on Windows
  handle = kernel.OpenProcess(0x1000, False, pid)
  if not handle:
    return False
  code = ctypes.c_ulong()
  kernel.GetExitCodeProcess(handle, ctypes.byref(code))
  kernel.CloseHandle(handle)
  return code.value == 259


def resets(text: str, said: float) -> float | None:
  """When a usage limit ends, from the words of the message and when it came."""
  if m := UNTIL.search(text):
    return seconds(m[1] + "+00:00") or None
  if not (m := RESETS.search(text)):
    return None
  try:
    zone = ZoneInfo(m[6]) if m[6] else None
  except (OSError, ValueError, KeyError):  # Windows has no list of time zones: this computer's own then
    zone = None
  then = datetime.fromtimestamp(said, zone)
  try:
    at = then.replace(hour=int(m[3]) % 12 + 12 * (m[5] == "p"), minute=int(m[4] or 0), second=0, microsecond=0)
    if m[1]:
      at = at.replace(month=MONTHS.index(m[1]) // 3 + 1, day=int(m[2]))
      if at < then - timedelta(days=1):
        at = at.replace(year=at.year + 1)
    elif at < then:
      at += timedelta(days=1)
  except ValueError:
    return None
  return at.timestamp()


def needs_human(why: str) -> bool:
  """Whether a blocked session says that it waits for Bryan. Without a word about it, the lead answers. With both, the first one counts."""
  bryan, lead = FOR_BRYAN.search(why or ""), FOR_THE_LEAD.search(why or "")
  return bryan is not None and (lead is None or bryan.start() < lead.start())


def place(state: str, updated: float, now: float, why: str = "") -> str:
  """Where on the page a session belongs. Only what is new can need a person."""
  if state in ("working", "waiting"):
    return "working"
  if now - updated < ASKING:
    if state == "blocked":
      return "attention" if needs_human(why) else "assistant"
    if state == "failed":
      return "failed"
    if state == "limit":
      return "limit"
  return "earlier"


def dated(entries: list[dict]) -> list[dict]:
  """An entry without a time of its own gets that of the one before it."""
  at = next((e["at"] for e in entries if e["at"]), 0.0)
  for e in entries:
    at = e["at"] = e["at"] or at
  return entries


def text_of(content) -> str:
  if isinstance(content, str):
    return content
  if isinstance(content, list):
    return "\n".join(c.get("text", "") if c.get("type") == "text" else f"({c.get('type')})" for c in content if isinstance(c, dict))
  return ""


def short(text: str, limit: int = LONGEST) -> str:
  return text if len(text) <= limit else text[: limit * 2 // 3] + f"\n... {len(text) - limit} characters left out ...\n" + text[-limit // 3 :]


def excerpt(text: str, at: int, length: int = 240) -> str:
  """What is around a place, with little before it: a phone shows two lines of this, and the place has to be in them."""
  start = max(at - 40, 0)
  if start and (space := re.search(r"\s", text[start:at])):
    start += space.end()
  end = at + length
  if end < len(text) and (space := text.rfind(" ", at + length // 2, end)) > 0:
    end = space
  return f"{'… ' if start else ''}{' '.join(text[start:end].split())}{' …' if end < len(text) else ''}"


# what is written into a conversation for the model: a background task reports, another session writes
NOTICE = re.compile(r"<(task-notification|cross-session-message)(?: [^>]*)?>.*?</\1>", re.S)
FROM = re.compile(r'<cross-session-message [^>]*?from-name="([^"]*)"')
MARK_OF_OTHERS = re.compile(r"<artifact-content-authored-by-others/>[^\S\n]*\n?[^\n]*\n?")
ABOUT_OTHERS = re.compile(r"\s*<artifact-content-authored-by-others/>.*\Z", re.S)


def told(text: str) -> str:
  """Such a notice as a person would say it: one plain line, and below it what was said."""

  def inside(tag: str, notice: str) -> str:
    start, end = notice.find(f"<{tag}>"), notice.rfind(f"</{tag}>")
    return notice[start + len(tag) + 2 : end].strip() if 0 <= start < end else ""

  out = []
  for m in NOTICE.finditer(text):
    if m[1] == "task-notification":
      out += [inside("summary", m[0]) or "A background task reported.", inside("event", m[0]), inside("result", m[0])]
    else:
      sender = FROM.match(m[0])
      out += [f"Message from {(sender and sender[1]) or 'another session'}", ABOUT_OTHERS.sub("", m[0][m[0].index(">") + 1 : m[0].rindex("</")]).strip()]
  return "\n\n".join(x for x in out if x) or text


def call_words(tool: str, a: dict) -> str:
  """For the few tools whose arguments are for the program, a line for a person."""
  match tool:
    case "SendMessage" if a.get("to"):
      to = str(a["to"])
      return f"Message to {'another session' if ':' in to else to}{': ' if a.get('summary') else ''}{a.get('summary') or ''}\n{a.get('message') or ''}".strip()
    case "TaskCreate" if a.get("subject"):
      return f"New step: {a['subject']}\n{a.get('description') or ''}".strip()
    case "TaskUpdate" if a.get("taskId"):
      return f"Step {a['taskId']}: {str(a.get('status') or a.get('subject') or 'changed').replace('_', ' ')}"
    case "AskUserQuestion" if isinstance(a.get("questions"), list):
      return "\n".join(f"Asks: {q['question']}" for q in a["questions"] if isinstance(q, dict) and q.get("question"))
  return ""


def call(tool: str, arguments) -> dict:
  words = call_words(tool, arguments) if isinstance(arguments, dict) else ""
  return {"tool": "" if words else tool.removeprefix("mcp__").replace("__", " "), "text": words or call_text(arguments)}


def call_text(arguments) -> str:
  """What a tool is asked to do: its description if it has one, then the rest."""
  if isinstance(arguments, str):
    try:
      arguments = json.loads(arguments)
    except ValueError:
      return arguments
  if not isinstance(arguments, dict):
    return ""
  first = [str(arguments[k]) for k in ("description", "command", "file_path", "path", "pattern", "query", "url") if arguments.get(k)]
  return "\n".join(first or (f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for k, v in arguments.items()))


def claude_entries(row: dict) -> list[dict]:
  """One line of a transcript, as the entries a person would want to read. Thinking, sign-ins and what is sent to the API are left out."""
  kind, at = row.get("type"), seconds(row.get("timestamp", ""))
  message = row.get("message")
  origin = row.get("origin")
  origin = origin.get("kind") if isinstance(origin, dict) else None
  if kind == "attachment" and isinstance(late := row.get("attachment"), dict) and late.get("type") == "queued_command":
    origin = late["origin"].get("kind") if isinstance(late.get("origin"), dict) else None  # what arrived while the agent was busy
    text = NOISE.sub("", text_of(late.get("prompt"))).strip()
    return [{"at": at, "who": "person", "text": text} if origin == "human" else {"at": at, "who": "note", "text": told(text)}] if text else []
  if kind == "user" and row.get("isCompactSummary") and isinstance(message, dict):  # dated before what it sums up
    return [{"at": 0.0, "who": "note", "text": MARK_OF_OTHERS.sub("", NOISE.sub("", text_of(message.get("content")))).strip()}]
  if kind not in ("user", "assistant") or not isinstance(message, dict) or (row.get("isMeta") and origin != "peer"):
    if row.get("subtype") == "compact_boundary":
      return [{"at": at, "who": "note", "text": "The conversation so far was summarized."}]
    return []
  content = message.get("content")
  if isinstance(content, str):
    content = [{"type": "text", "text": content}]
  out = []
  for part in content if isinstance(content, list) else []:
    if not isinstance(part, dict):
      continue
    match part.get("type"):
      case "text":
        if text := NOISE.sub("", str(part.get("text", ""))).strip():
          # a helper's first message is from the agent that started it
          mine = kind == "user" and origin in ("human", None) and not row.get("isSidechain") and not text.startswith("<task-notification>")
          who = "agent" if kind == "assistant" else "person" if mine else "note"
          out.append({"at": at, "who": who, "text": told(text) if who == "note" else text})
          if row.get("isApiErrorMessage"):
            out[-1]["error"] = True
      case "tool_use":
        out.append({"at": at, "who": "tool", **call(str(part.get("name", "")), part.get("input"))})
      case "tool_result":
        out.append({"at": at, "who": "result", "text": text_of(part.get("content")), "error": bool(part.get("is_error"))})
  return out


def dsh_entries(row: dict) -> list[dict]:
  data, at = row.get("data") or {}, seconds(row.get("time", 0))
  match row.get("type"):
    case "user/message":
      source = data.get("source") or {}
      person = source.get("kind") in ("user", "human", "rpc", "client", None) or source.get("rpcId")
      text = NOISE.sub("", text_of(data.get("content"))).strip()
      return [{"at": at, "who": "person" if person else "note", "text": text}] if text and source.get("kind") not in OWN_NOTES else []
    case "assistant/message":
      parts = (data.get("message") or {}).get("content")
      text = "\n".join(c.get("text", "") for c in parts if isinstance(c, dict) and c.get("type") == "text") if isinstance(parts, list) else ""
      return [{"at": at, "who": "agent", "text": text}] if text.strip() else []
    case "tool/call":
      return [{"at": at, "who": "tool", "tool": str(data.get("name", "")), "text": call_text(data.get("arguments"))}]
    case "tool/result":
      message = data.get("message") or {}
      return [{"at": at, "who": "result", "text": text_of(message.get("content")), "error": bool(message.get("isError"))}]
    case "approval/asked":
      return [{"at": at, "who": "note", "text": f"Asked to approve {data.get('toolName', 'something')}: {data.get('reason', '')}"}]
    case "llm/retry":
      return [{"at": at, "who": "note", "error": True, "text": f"The model didn't answer: {(data.get('failure') or {}).get('message', '')}"}]
    case "turn/end":
      reason = data.get("reason") or {}
      if reason.get("kind") == "aborted":
        return [{"at": at, "who": "note", "text": "Stopped by you."}]
      if reason.get("kind") not in ("completed", None):
        said = (reason.get("error") or {}).get("message") or "It was cut off."
        return [{"at": at, "who": "note", "error": True, "text": str(said)}]
    case "compaction/end":
      return [{"at": at, "who": "note", "text": "The conversation so far was summarized."}]
  return []


def trees_in(text: str) -> list[str]:
  return [a or b for a, b in re.findall(r"WhiskersPilot-([a-z][a-z0-9]+)|worktrees[\\/]+([a-z][a-z0-9-]+)", text)]


@dataclass
class DshFile:
  """A DSH session. Its file is many small zstd frames, added to as it goes."""

  path: Path
  read: int = 0
  title: str = ""
  created: float = 0.0
  last: float = 0.0
  cwd: str = ""
  busy: bool = False
  failed: str = ""
  asked: dict = field(default_factory=dict)
  jobs: dict = field(default_factory=dict)
  todos: list = field(default_factory=list)
  finished: list = field(default_factory=list)
  links: dict = field(default_factory=dict)
  trees: Counter = field(default_factory=Counter)
  helper: bool = False
  entries: list = field(default_factory=list)

  def update(self) -> None:
    import zstandard

    size = self.path.stat().st_size
    if size < self.read:
      self.__init__(self.path)
    if size == self.read:
      return
    with open(self.path, "rb") as f:
      f.seek(self.read)
      raw = f.read(size - self.read)
    try:
      text = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(raw), read_across_frames=True).read()
    except zstandard.ZstdError:
      return
    if not text.endswith(b"\n"):  # the last frame is still being written
      return
    self.read = size
    for line in text.splitlines():
      try:
        self.take(json.loads(line))
      except (ValueError, AttributeError, TypeError):
        continue

  def take(self, row: dict) -> None:
    data = row.get("data") or {}
    self.last = max(self.last, seconds(row.get("time", 0)))
    match row.get("type"):
      case "session":
        self.created, self.cwd = seconds(row.get("createdAt", 0)), str(row.get("cwd", ""))
        self.helper = bool(row.get("delegationDepth"))
      case "session/title":
        self.title = str(data.get("title", ""))
      case "turn/start":
        self.busy, self.failed = True, ""
      case "turn/end":
        reason = data.get("reason") or {}
        said = str((reason.get("error") or {}).get("message") or "It ended with an error.")
        self.busy, self.failed = False, said if reason.get("kind") in ("error", "failed", "llm-error") else ""
        self.asked.clear()
      case "approval/asked":
        self.asked[data.get("id")] = str(data.get("toolName", ""))
      case "approval/decided":
        self.asked.pop(data.get("id"), None)
      case "job/registered":
        self.jobs[data.get("jobId")] = {"label": str(data.get("label", "")), "since": seconds(data.get("startedAt", 0))}
      case "job/settled":
        self.jobs.pop(data.get("jobId"), None)
      case "todo/write":
        self.todos = [{"text": str(t.get("content", "")), "state": str(t.get("status", ""))} for t in data.get("todos", [])]
        more = sum(t["state"] == "completed" for t in self.todos) - len(self.finished)
        self.finished = self.finished + [seconds(row.get("time", 0))] * more if more >= 0 else self.finished[:more]
    for entry in dsh_entries(row):
      if entry["who"] == "agent":
        self.links |= dict.fromkeys(URL.findall(entry["text"]))
      self.trees.update(trees_in(entry["text"][:LONGEST]))
      self.entries.append(entry | {"text": short(entry["text"])})


class Sources:
  def __init__(self, claude: Path | None = None, dsh: Path | None = None, redact: Redactor | None = None, notes: Path | None = None, chosen: Path = CHOSEN):
    self.claude = claude or Path.home() / ".claude"
    self.dsh = dsh or Path.home() / ".dsh"
    self.redact = (
      redact
      if redact is not None
      else Redactor([hosts.CONFIG / "mapbox.token"], [REPO / "STATUS.md", *REPO.glob("docs/whiskerspilot/*.md"), *hosts.HERE.glob("*.py")])
    )
    self._lock = threading.RLock()
    self.chosen = chosen
    self._tails: dict[Path, tuple[tuple, dict]] = {}
    self._learned: dict[Path, int] = {}
    self._notes = notes
    self._told: dict[str, list] = read_json(notes) if notes else {}  # {transcript: [bytes looked through, [lines with something in them]]}
    self._dsh: dict[Path, DshFile] = {}
    self._paths: dict[str, Path] = {}
    self._small: dict[str, tuple[tuple, dict]] = {}
    self._reading: dict[Path, int] = {}  # how far a long transcript is that somebody waits for

  # *** which are about this project ***

  def chosen_dsh(self) -> set[str]:
    ids = read_json(self.chosen).get("dsh")
    return {str(i).removeprefix("dsh:") for i in ids} if isinstance(ids, list) else set()

  def ours(self, session: str) -> bool:
    """By the id with its source in front, for what isn't in the list."""
    source, _, name = session.partition(":")
    if source == "dsh":
      return name in self.chosen_dsh()
    path = self.transcript(name)
    return path is not None and OURS.search(path.parent.name) is not None

  # *** files ***

  def transcript(self, session: str, agent: str = "") -> Path | None:
    known = self._paths.get(f"{session}/{agent}")
    if known is None or not known.is_file():
      pattern = f"*/{session}/subagents/**/{agent}.jsonl" if agent else f"*/{session}.jsonl"
      known = next(iter((self.claude / "projects").glob(pattern)), None)
      if known is not None:
        self._paths[f"{session}/{agent}"] = known
    return known

  def _transcripts(self) -> list[tuple[os.DirEntry, bool]]:
    """All of them, and whether each is of this project, from one look at each folder. A look per session was 1200 folders a round on 2026-12-29."""
    folders = [f for f in listing(self.claude / "projects") if f.is_dir()]
    return [(e, OURS.search(f.name) is not None) for f in folders for e in listing(Path(f.path)) if e.name.endswith(".jsonl")]

  def _read_small(self, path: Path) -> dict:
    """read_json, but only again when the file changed: opening hundreds of files is what takes long while the computer is busy."""
    try:
      stat = path.stat()
    except OSError:
      return {}
    key = (stat.st_size, stat.st_mtime_ns)
    if (old := self._small.get(str(path))) and old[0] == key:
      return old[1]
    if value := read_json(path):  # empty is one that is being written right now
      self._small[str(path)] = key, value
    return value

  def dsh_file(self, session: str) -> DshFile | None:
    path = next(iter((self.dsh / "sessions").glob(f"*/session-{session}/*.jsonl.zstd")), None)
    return self._open_dsh(path) if path else None

  def _open_dsh(self, path: Path) -> DshFile:
    with self._lock:
      item = self._dsh.setdefault(path, DshFile(path))
      before = len(item.entries)
      item.update()
      for entry in item.entries[before if len(item.entries) >= before else 0 :]:
        if entry["who"] == "person":
          self.redact.learn(entry["text"])
      if len(self._dsh) > MOST_DSH + 10:
        self._dsh.pop(next(p for p in self._dsh if p != path))
      return item

  def prepare(self, path: Path) -> float | None:
    """None if the conversation can be shown now. Otherwise it is being looked through, and this is how much of it is done."""
    if self.looked_through(path):
      return None
    with self._lock:
      if path not in self._reading:
        self._reading[path] = self._learned.get(path, 0)
        threading.Thread(target=self._read_ahead, args=(path,), daemon=True).start()
    return self._reading.get(path, 0) / max(path.stat().st_size, 1)

  def _read_ahead(self, path: Path) -> None:
    try:
      self.learn(path)
      self._remember()
    finally:
      self._reading.pop(path, None)

  def learn(self, path: Path, slowly: bool = False) -> None:
    """Every message a person typed in this transcript, before anything of it is shown."""
    try:
      size = path.stat().st_size
      start, lines = self._learned.get(path, 0), self._told.get(str(path), [0, []])[1]
      if size <= start:
        return
      with open(path, "rb") as f:
        if not start and self._told.get(str(path), [0])[0] <= size:
          for at in lines:
            f.seek(at)
            self._learn_line(f.readline())
          start = self._told.get(str(path), [0])[0]
        f.seek(start)
        began, first = time.monotonic(), start
        for line in f:
          if not line.endswith(b"\n"):
            break
          if path in self._reading:
            self._reading[path] = start
          typed = any(mark in line for mark in (b'"type":"user"', b'"queue-operation"', b'"queued_command"'))
          if typed and b'"tool_result"' not in line and self._learn_line(line):
            lines = [*lines, start]
          start += len(line)
          if slowly and (ahead := (start - first) / SPEED - (time.monotonic() - began)) > 0.05:
            time.sleep(ahead)
      with self._lock:
        self._learned[path] = start
        self._told[str(path)] = [start, lines]
    except OSError:
      pass

  def _learn_line(self, line: bytes) -> bool:
    before = len(self.redact)
    try:
      row = json.loads(line)
    except ValueError:
      return False
    if row.get("type") == "queue-operation":
      self.redact.learn(str(row.get("content") or ""))
    if row.get("isCompactSummary"):
      self.redact.learn(text_of((row.get("message") or {}).get("content")))
    for entry in claude_entries(row):
      if entry["who"] == "person":
        self.redact.learn(entry["text"])
    return len(self.redact) > before

  def looked_through(self, path: Path, now: bool = True) -> bool:
    """Whether what is in it may be shown. A little that is new is looked through right now, unless nobody waits for it."""
    try:
      left = path.stat().st_size - self._learned.get(path, 0)
      if left <= 0:
        return True
      if now and left < AT_ONCE:
        self.learn(path)
        return True
    except OSError:
      pass
    return False

  def look_through(self, days: float = 2.0) -> None:
    """Everything recent, the newest first, without hurry. For a thread of its own."""
    now = time.time()  # noqa: TID251
    for path in sorted((self.claude / "projects").glob("*/*.jsonl"), key=lambda p: (not OURS.search(p.parent.name), -p.stat().st_mtime)):
      if now - path.stat().st_mtime < days * 86400:
        self.learn(path, slowly=True)
        self._remember()

  def _remember(self) -> None:
    if self._notes:
      self._notes.parent.mkdir(parents=True, exist_ok=True)
      partial = self._notes.with_suffix(".partial")
      with self._lock:
        partial.write_text(json.dumps(self._told), encoding="utf-8")
        partial.replace(self._notes)

  def tail(self, path: Path) -> dict:
    """What the end of a transcript says about its session."""
    try:
      stat = path.stat()
    except OSError:
      return {}
    key = (stat.st_size, stat.st_mtime_ns)
    if (old := self._tails.get(path)) and old[0] == key:
      return old[1]
    with open(path, "rb") as f:
      f.seek(max(stat.st_size - TAIL, 0))
      raw = f.read()
    # Claude adds lines without a time to old files, so a file's date says nothing about its conversation
    found: dict = {"title": "", "last": 0.0, "doing": "", "said": "", "error": "", "links": [], "cost": None}
    links: dict[str, None] = {}
    for line in raw.splitlines()[1 if stat.st_size > TAIL else 0 :]:
      try:
        row = json.loads(line)
      except ValueError:
        continue
      match row.get("type"):
        case "custom-title":
          found["title"] = str(row.get("customTitle", ""))
        case "ai-title" if not found["title"]:
          found["title"] = str(row.get("aiTitle", ""))
        case "cost-state":
          found["cost"] = row.get("totalCostUSD")
      if row.get("type") in ("user", "assistant"):
        found["last"] = max(found["last"], seconds(row.get("timestamp", "")))
      for entry in claude_entries(row):
        if entry["who"] == "tool":
          found["doing"] = ": ".join(x for x in (entry["tool"], entry["text"].split("\n")[0]) if x)
        elif entry["who"] == "agent":
          found["said"] = entry["text"]
          links |= dict.fromkeys(URL.findall(entry["text"]))
      if row.get("isApiErrorMessage"):
        found["error"] = found["said"]
      elif row.get("type") == "assistant":
        found["error"] = ""
    trees = Counter(trees_in(raw.decode("utf-8", "replace")))
    found["tree"] = trees.most_common(1)[0][0] if trees else ""
    found["links"] = list(links)[-8:]
    self._tails[path] = key, found
    return found

  # *** sessions ***

  def steps(self, session: str) -> tuple[list[dict], float | None]:
    """The task list, and how many seconds the rest takes at the pace so far. None if there is too little to say."""
    out, finished = [], []
    paths = [Path(e.path) for e in listing(self.claude / "tasks" / session) if e.name.endswith(".json")]
    for path in sorted(paths, key=lambda p: (len(p.stem), p.stem)):
      task = self._read_small(path)
      if not task or task.get("status") == "deleted":
        continue
      out.append({"text": self.redact(str(task.get("subject", ""))), "state": str(task.get("status", ""))})
      if task.get("status") == "completed":
        finished.append(path.stat().st_mtime)
    return out, pace(finished, sum(t["state"] != "completed" for t in out))

  def sessions(self, now: float | None = None) -> list[dict]:
    now = now or time.time()  # noqa: TID251 - compared with the files' dates
    live = {o["sessionId"]: o for p in (self.claude / "sessions").glob("*.json") if (o := read_json(p)).get("sessionId") and alive(o.get("pid"))}
    rows, seen = [], set()
    transcripts, paths = self._transcripts(), {}
    for entry, _ in transcripts:
      paths.setdefault(entry.name.removesuffix(".jsonl"), Path(entry.path))
    for folder in listing(self.claude / "jobs"):
      job = self._read_small(Path(folder.path) / "state.json")
      ids = [i for i in (job.get("resumeSessionId"), job.get("sessionId")) if isinstance(i, str)]
      if not ids or ids[0] in seen:
        continue
      seen |= set(ids)
      running = next((live[i] for i in ids if i in live), None)
      rows.append(self._claude_row(ids[0], job, running, now, paths.get(ids[0])))
    for session, running in live.items():
      if session not in seen:
        seen.add(session)
        rows.append(self._claude_row(session, {}, running, now, paths.get(session)))
    mine, others = [], []
    for entry, ours in transcripts:
      session = entry.name.removesuffix(".jsonl")
      if session not in seen and ID.fullmatch(f"claude:{session}"):
        seen.add(session)
        with contextlib.suppress(OSError):  # gone since
          (mine if ours else others).append((entry.stat().st_mtime, session))
    for modified, session in mine + sorted(others, reverse=True)[:MOST]:  # another project's many small ones must not push these out
      if now - modified < RECENT_DAYS * 86400:
        rows.append(self._claude_row(session, {}, None, now, paths[session]))
    rows += self._dsh_rows(now)
    for r in rows:
      r["place"] = place(r["state"], r["updated"], now, r.get("why", ""))
    order = ("attention", "assistant", "working", "failed", "limit", "earlier")
    return sorted(rows, key=lambda r: (order.index(r["place"]), -r["updated"]))

  def _claude_row(self, session: str, job: dict, running: dict | None, now: float, path: Path | None) -> dict:
    if path:
      self._paths[f"{session}/"] = path
    end = self.tail(path) if path else {}
    state = str(job.get("state", ""))
    if running is not None:
      status = running.get("status")
      if status == "busy":
        state = "working"
      elif state != "blocked":  # a command still runs, or it set itself an alarm
        state = "waiting" if status == "shell" or state == "working" else "idle"
    elif state == "working":
      state = "failed"  # it says it works, but there is no process
    elif state not in ("blocked", "done", "failed"):
      state = "stopped"
    why = ""
    if state == "blocked":
      why = str(job.get("needs") or "It waits for an answer.")
    elif state == "failed":
      why = "Its process is gone, but it hadn't finished." if job.get("state") == "working" else str(job.get("detail") or "")
    elif end.get("error") and state not in ("working", "waiting", "done"):
      why, state = end["error"], "failed"
    updated = max(end.get("last", 0), seconds(job.get("updatedAt", ""))) or seconds((running or {}).get("startedAt") or 0)
    if not updated and path:
      updated = path.stat().st_mtime
    until = None
    if state in ("blocked", "failed") and LIMIT.match(why):
      state, until = "limit", resets(why, updated)
    steps, left = self.steps(session)
    cwd = str(job.get("cwd") or (running or {}).get("cwd") or "")
    folder = Path(cwd).name or re.sub(r"^.*-(?:Documents|Downloads|scratch-workspaces)-", "", path.parent.name if path else "")
    kind = "background" if job else "desktop" if (running or {}).get("entrypoint") == "claude-desktop" else "session"
    doing = end.get("doing", "") if state == "working" else str(job.get("detail") or "") or end.get("said", "")
    text = self.redact
    if path and not self.looked_through(path, now=running is not None or state in ("blocked", "failed", "limit")):
      doing = "Still being looked through for passwords." if state in ("working", "waiting", "blocked") else ""
      why, steps, job = why and "Open it to see why.", [], {k: v for k, v in job.items() if k != "fan"}
    return {
      "id": f"claude:{session}", "source": "claude",
      "ours": bool(OURS.search(cwd) or (path and OURS.search(path.parent.name))), "kind": kind, "state": state, "updated": updated, "resets": until,
      "name": text(str(job.get("name") or (running or {}).get("name") or end.get("title") or session[:8]))[:120],
      "doing": short(text(doing), 300), "why": short(text(why), 500), "started": seconds(job.get("createdAt") or (running or {}).get("startedAt") or 0),
      "folder": folder,
      "tree": str(job.get("worktreeBranch") or end.get("tree", "")), "steps": steps, "eta": left if state in ("working", "waiting") else None,
      "running": [text(str(x.get("label", "")))[:120] for x in job.get("fan") or [] if x.get("kind") != "todo"] if state in ("working", "waiting") else [],
      "links": end.get("links", []), "dollars": end.get("cost"),
    }  # fmt: skip

  def _dsh_rows(self, now: float) -> list[dict]:
    rows, text = [], self.redact
    files = sorted((self.dsh / "sessions").glob("*/session-*/*.jsonl.zstd"), key=lambda p: p.stat().st_mtime, reverse=True)
    chosen = self.chosen_dsh()
    mine = [p for p in files if p.parent.name.removeprefix("session-") in chosen]
    for path in mine + [p for p in files if p not in mine][:MOST_DSH]:
      try:
        item = self._open_dsh(path)
      except (OSError, ImportError):
        continue
      if not item.entries:  # opened and never used
        continue
      updated = item.last or path.stat().st_mtime
      fresh = now - updated < 1800  # a turn that was cut off never says that it ended
      state = "blocked" if item.asked and fresh else "failed" if item.failed else "idle" if not item.busy else "working" if fresh else "stopped"
      why, until = item.failed, None
      if state == "blocked":
        why = f"It waits for you to approve {', '.join(item.asked.values())}."
      elif state == "failed" and LIMIT.match(why):
        state, until = "limit", resets(why, updated)
      doing = next((e for e in reversed(item.entries) if e["who"] in ("tool", "agent")), None)
      left = pace(item.finished, sum(t["state"] != "completed" for t in item.todos))
      rows.append({
        "id": f"dsh:{path.parent.name.removeprefix('session-')}", "source": "dsh", "ours": path in mine,
        "kind": "helper" if item.helper else "session", "state": state,
        "updated": updated, "resets": until, "name": text(item.title)[:120] or path.parent.name[8:16],
        "doing": short(text((f"{doing['tool']}: " if doing.get("tool") else "") + doing["text"].strip().split("\n")[0]), 300) if doing else "",
        "why": short(text(why), 500), "started": item.created, "folder": re.split(r"[\\/]", item.cwd)[-1],
        "tree": item.trees.most_common(1)[0][0] if item.trees else "", "steps": [t | {"text": text(t["text"])} for t in item.todos],
        "eta": left if state == "working" else None, "links": list(item.links)[-8:], "dollars": None,
        "running": [text(j["label"])[:120] for j in item.jobs.values() if now - j["since"] < 86400] if state == "working" else [],
      })  # fmt: skip
    return rows

  # *** reading and searching ***

  def clean(self, entries: list[dict]) -> list[dict]:
    return [e | {"text": short(self.redact(e["text"]))} for e in entries]

  def agents(self, session: str) -> list[dict]:
    path = self.transcript(session)
    if path is None:
      return []
    found = sorted(path.with_suffix("").glob("subagents/**/agent-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:60]
    return [{"id": f"claude:{session}/{p.stem}", "name": self.redact(str(read_json(p.with_suffix('.meta.json')).get("description") or p.stem)),
      "updated": p.stat().st_mtime}
            for p in found]  # fmt: skip

  def chat(self, which: str, before: int | None = None, after: int | None = None) -> dict | None:
    """A page of a conversation. first and last are where to go on: bytes for Claude, entries for DSH."""
    m = ID.fullmatch(which)
    if m is None:
      return None
    if m[1] == "dsh":
      item = self.dsh_file(m[2])
      if item is None:
        return None
      end = len(item.entries) if before is None else min(max(before, 0), len(item.entries))
      start = max(end - 150, 0) if after is None else min(max(after, 0), end)
      return {"entries": self.clean(item.entries[start:end]), "first": start, "last": end}
    path = self.transcript(m[2], m[3] or "")
    if path is None:
      return None
    if (done := self.prepare(path)) is not None:
      return {"entries": [], "first": 0, "last": 0, "preparing": done}
    size = path.stat().st_size
    end = size if before is None else min(max(before, 0), size)
    start = max(end - PAGE, 0) if after is None else min(max(after, 0), end)
    with open(path, "rb") as f:
      first, last, entries = self._page(f, start, end, after is None)
      for _ in range(7):  # a page can be one picture: go on until there is something to read
        if after is not None or not first or len(entries) >= ENOUGH:
          break
        first, _, older = self._page(f, max(first - PAGE, 0), first, True)
        entries = older + entries
    return {"entries": self.clean(dated(entries)), "first": first, "last": last}

  def _page(self, f, start: int, end: int, backwards: bool) -> tuple[int, int, list[dict]]:
    if start and backwards:
      f.seek(start - 1)
      f.readline()  # to the beginning of a line
      if f.tell() >= end:  # one line longer than a page
        f.seek(start)
        while start and b"\n" not in f.read(PAGE)[:-1]:
          start = max(start - PAGE, 0)
          f.seek(start)
        f.seek(start)
        if start:
          f.readline()
      start = f.tell()
    f.seek(start)
    raw = f.read(end - start)
    whole = raw.rfind(b"\n") + 1
    return start, start + whole, [e for line in raw[:whole].splitlines() for e in self._row(line)]

  @staticmethod
  def _row(line: bytes) -> list[dict]:
    try:
      return claude_entries(json.loads(line))
    except (ValueError, AttributeError, TypeError):
      return []

  def _lines(self, which: str, needle: bytes) -> Iterator[tuple[int, list[dict]]]:
    """(where to open the viewer, entries) of what may contain it, the newest last."""
    m = ID.fullmatch(which)
    if m is None:
      return
    if m[1] == "dsh":
      if item := self.dsh_file(m[2]):
        for i, entry in enumerate(item.entries):
          yield i + 1, [entry]
      return
    if (path := self.transcript(m[2], m[3] or "")) is None:
      return
    self.learn(path)
    at = max(path.stat().st_size - SEARCHED, 0)
    with open(path, "rb") as f:
      f.seek(at)
      at += len(f.readline()) if at else 0
      for line in f:
        at += len(line)
        if not needle or needle in line.lower():
          yield at, self._row(line)

  def search(self, words: str, which: str | None = None, limit: int = 100, budget: float = 6.0, everything: bool = False) -> dict:
    """In one conversation, or in the recent ones of this project, or of all, until the time is up. What is hidden can't be found either."""
    began = time.monotonic()
    wanted = words.lower().strip()
    if len(wanted) < 2:
      return {"hits": [], "whole": True}
    needle = json.dumps(wanted)[1:-1].encode() if wanted.isascii() else b""
    hits: list[dict] = []
    whole = True
    sessions = [{"id": which, "name": ""}] if which else [s for s in self.sessions() if everything or s["ours"]]
    for session in sessions:
      mine: list[dict] = []
      m = ID.fullmatch(session["id"])
      if not which and m and m[1] == "claude" and self._learned.get(self.transcript(m[2]) or Path(), 0) == 0:
        whole = False
        continue
      for at, entries in self._lines(session["id"], needle):
        if time.monotonic() - began > budget:
          return {"hits": hits + mine[::-1][:limit], "whole": False}
        for entry in entries:
          if wanted not in entry["text"].lower():
            continue
          text = self.redact(entry["text"])
          if (found := text.lower().find(wanted)) >= 0:
            mine.append(
              {
                "kind": "conversation",
                "id": session["id"],
                "name": session["name"],
                "at": entry["at"],
                "who": entry["who"],
                "open": at,
                "text": excerpt(text, found),
              }
            )
      hits += mine[::-1][: limit if which else 8]
      if len(hits) >= limit:
        return {"hits": hits[:limit], "whole": False}
    return {"hits": hits, "whole": whole}

  # *** plans ***

  def plans(self, words: str = "") -> list[dict]:
    """All of them, or those with these words and where the words are."""
    out = []
    root = self.claude / "plans"
    for path in sorted(root.glob("**/*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:100]:
      m = re.match(r"([0-9a-f]{8}-[0-9a-f-]{27})-drafts", path.parent.name)
      text = self.redact(path.read_text(encoding="utf-8", errors="replace"))
      if words and (at := text.lower().find(words.lower())) < 0:
        continue
      title = next((line.lstrip("# ").strip() for line in text.splitlines() if line.strip()), path.stem)
      out.append({"name": path.relative_to(root).as_posix(), "title": title[:140], "updated": path.stat().st_mtime, "session": f"claude:{m[1]}" if m else "",
        "ours": bool(m) and self.ours(f"claude:{m[1]}"),
        "text": excerpt(text, at) if words else ""})  # fmt: skip
    return out

  def plan(self, name: str) -> str | None:
    if name not in {p["name"] for p in self.plans()}:  # only what is listed, so no way out of the folder
      return None
    return self.redact((self.claude / "plans" / name).read_text(encoding="utf-8", errors="replace"))


def pace(finished: list[float], left: int) -> float | None:
  if len(finished) < 3 or not left:
    return None
  finished = sorted(finished)
  each = (finished[-1] - finished[0]) / (len(finished) - 1)
  return each * left if each > 5 else None
