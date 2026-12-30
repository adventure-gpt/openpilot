"""Takes secrets out of text before it goes anywhere.

Three nets, because a pasted password looks like nothing in particular:
  patterns   keys, tokens, sign-ins in addresses, "password: ..."
  files      the exact contents of this project's own token file. The programs' sign-ins are never opened: sources.py doesn't pass them on
  learned    what a person typed next to a word like password, or as a message of its own. From then on it is masked everywhere, also where an agent
             repeats it in a command. Learned values are kept in memory only, never written or shown.
It rather masks too much than too little. No pattern may take longer than a few times the length of the text: tools print megabytes in one line.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

MASK = "[hidden]"
WORDS = r"pass(?:word|wd|code|phrase|wort)?s?|pwd?s?|pin(?:\s*code)?|secrets?|token|api[ _-]?key|credentials?|log[ -]?in|sign[ -]?in"
NEAR = re.compile(rf"\b(?:{WORDS})\b", re.I)
PATTERNS = [
  re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
  re.compile(r"\b(?:sk|pk|rk|tk)[-_.][A-Za-z0-9_.-]{16,}"),
  re.compile(r"\b(?:gh[pousr]_|github_pat_|glpat-|xox[abprs]-|hf_|AIza|AKIA|ASIA|tskey-|npm_)[A-Za-z0-9_-]{10,}"),
  re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)?"),
  re.compile(r"(?<=rtmp://)[^\s\"'|\]]+|(?<=rtmps://)[^\s\"'|\]]+|\blive_\d+_\w{10,}"),  # where one streams to, with the key in the address
  re.compile(r"(?<=://)[^\s/:@\"']+:[^\s/@\"']+(?=@)"),
  re.compile(r"(?i)(?<=bearer )[A-Za-z0-9._~+/=-]{12,}"),
  re.compile(r"(?i)(?<=basic )[A-Za-z0-9+/]{12,}={0,2}"),
  re.compile(r"(?i)(?:set-)?cookie: *[^\r\n\"']+"),
  re.compile(r"(?i)[?&](?:access_token|token|key|sig|signature|auth|code|secret|password)=[^&\s\"'<>]+"),
]
# password = "x", "password": "x", PASSWORD=x, --password x, password is x
ASSIGNED = re.compile(
  r"""(?ix) ( (?:pass(?:word|wd|code|phrase)?|pwd|secret|api[_-]?key|auth[_-]?token|access[_-]?token|token|credential) [\w-]{0,40} ["']? \s{0,8}
      (?: [:=]+ \s* | \s is \s+ | \s (?=["']) ) ["'`]? ) ( [^\s"'`,;<>]{4,} )"""
)
CODE = re.compile(r"^(?:[\w.]+\(.*|self\..*|os\..*|None|True|False|null|true|false|str|int|bytes|\$.*|\{.*|<.*|\[.*|\w+\.\w+.*)$")
BLOB = re.compile(r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{40,}\b")
TOKEN = re.compile(r"[^\s\"'`<>,;()\[\]{}]+")
PLAIN = re.compile(
  r"https?://.*|[A-Za-z]:[\\/].*|[~./\\].*|[\w.-]+[/\\].*|\d+(?:[.,:/-]\d+)*[a-z%]{0,3}|\d{1,3}-(?:hour|minute|second|mile|day|week|foot|inch|mph)s?|[\w-]+\.(?:py|md|json|toml|sh|js|html|txt|h|cc|zst)(?::\d+)?"
)


def odd(word: str) -> bool:
  """Whether a word looks chosen rather than written: letters mixed with digits or signs."""
  if not 6 <= len(word) <= 128 or PLAIN.fullmatch(word):
    return False
  inside = word.strip("*_~.,:;?")  # punctuation and Markdown around it
  if len(inside) < 6 or PLAIN.fullmatch(inside) or re.fullmatch(r"[A-Za-z_-]+(?:[+=|:*/&]+[A-Za-z_-]+)+", inside):  # words joined by signs
    return False
  letters, digits = any(c.isalpha() for c in inside), any(c.isdigit() for c in inside)
  signs = any(c in "!@#$%^&*+=~|?" for c in inside)
  mixed = bool(re.search(r"[a-z][A-Z]", inside)) and not re.fullmatch(r"[A-Z]?[a-z]+(?:[A-Z][a-z]+)*", inside)
  return (letters and digits and "/" not in inside) or (signs and (letters or digits)) or mixed


class Redactor:
  def __init__(self, files: list[Path] | None = None, ordinary: list[Path] | None = None):
    """ordinary: published texts of this project. A word from them is no secret, and hiding "pipeline" everywhere would help nobody."""
    self._ordinary: set[str] = set()
    for path in ordinary or []:
      try:
        self._ordinary |= {w.lower() for w in re.findall(r"[\w-]{4,}", path.read_text(encoding="utf-8", errors="replace"))}
      except OSError:
        pass
    self._known: set[str] = set()
    self._pattern: re.Pattern | None = None
    self._lock = threading.Lock()
    for path in files or []:
      try:
        for word in path.read_text(encoding="utf-8", errors="replace").split():
          self.remember(word)
      except OSError:
        pass

  def __len__(self) -> int:
    return len(self._known)

  def remember(self, word: str) -> None:
    word = word.strip()
    if len(word) < 6 or MASK in word or word.lower() in self._ordinary:
      return
    with self._lock:
      if word not in self._known:
        self._known.add(word)
        self._pattern = re.compile("|".join(re.escape(w) for w in sorted(self._known, key=len, reverse=True)))

  def learn(self, text: str) -> None:
    """From something a person typed."""
    stripped = text.strip()
    if " " not in stripped and "\n" not in stripped and odd(stripped):
      self.remember(stripped)
      return
    lines = text.splitlines()
    for i, line in enumerate(lines):
      if len(line) > 2000 or not NEAR.search(line):
        continue
      for found in ASSIGNED.finditer(line):
        if odd(found[2].rstrip(".")) or (len(found[2]) >= 8 and found[2].isalpha() and re.search(r"[:=]", found[1])):
          self.remember(found[2].rstrip(".,"))
      for near in (line, *lines[i + 1 : i + 2]):  # also on the line below it
        for word in TOKEN.findall(near):
          if odd(word):
            self.remember(word.strip("*_~.,:;?"))

  def __call__(self, text: str | None) -> str:
    if not text:
      return ""
    if self._pattern is not None:
      text = self._pattern.sub(MASK, text)
    for pattern in PATTERNS:
      text = pattern.sub(MASK, text)
    text = ASSIGNED.sub(lambda m: m[0] if CODE.match(m[2]) else m[1] + MASK, text)
    return BLOB.sub(MASK, text)
