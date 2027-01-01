"""The page about all agents in a real browser, with made-up sessions. Needs Playwright with Chromium, which the build server doesn't have:

  uv run --no-project --with playwright --with zstandard --with numpy --with pycapnp==2.1.0 python -m unittest openpilot.whiskers.tests.test_ops_page

With SHOTS=folder it also leaves pictures there.
"""

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from openpilot.tools.whiskers.pipeline.ops import improvements, progress, server, sources
from openpilot.tools.whiskers.pipeline.ops.redact import Redactor
from openpilot.whiskers.tests.test_ops_improvements import made_up

try:
  import zstandard
  from playwright.sync_api import Error, sync_playwright
except ImportError:
  sync_playwright, Error = None, Exception  # test_ops_phone.py takes both from here

NOW = time.time()  # noqa: TID251 - the page compares with the real time
ASKS, LIMITED, OLD_LIMIT, OLD_QUESTION, BUSY, DEEP, FOREIGN, FOREIGN_BUSY, FOREIGN_DEEP, ASSISTANT = (
  f"aaaaaaaa-0000-4000-8000-00000000000{i}" for i in range(10)
)
OURS, THEIRS = "C--x-Documents-WhiskersPilot", "C--x-Documents-worldGame"
LIMIT = "rate limited — wait and retry · You've hit your weekly limit · resets Dec 29, 2am (America/New_York)"


def iso(at):
  return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(at))


def row(kind, text, at, **more):
  return {"type": kind, "timestamp": iso(at), "message": {"role": kind, "content": [{"type": "text", "text": text}]}} | more


@unittest.skipIf(sync_playwright is None, "needs playwright and zstandard")
class PageCase(unittest.TestCase):
  """Without tests of its own: test_ops_phone.py uses it too."""

  @classmethod
  def setUpClass(cls):
    cls.play = sync_playwright().start()
    cls.addClassCleanup(cls.play.stop)
    cls.browser = cls.play.chromium.launch(args=["--disable-gpu"])
    cls.addClassCleanup(cls.browser.close)

  def setUp(self):
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Windows: a list may still be being made from it
    self.addCleanup(folder.cleanup)
    self.tmp = Path(folder.name)
    self.claude, self.web = self.tmp / "claude", self.tmp / "web"
    for name in (f"projects/{OURS}", f"projects/{THEIRS}", "jobs", "sessions", "plans"):
      (self.claude / name).mkdir(parents=True)
    (self.tmp / "chosen.json").write_text(json.dumps({"dsh": [DEEP]}))
    (self.claude / "plans" / f"{BUSY}-drafts").mkdir()
    (self.claude / "plans" / "other.md").write_text("# The tulip shop\n")
    (self.claude / "plans" / f"{BUSY}-drafts" / "a.md").write_text("# The tulip plan\n\n## Steps\n1. **Dig**\n")
    shutil.copytree(server.WEB, self.web)
    self.enterContext(mock.patch.object(improvements, "FOLDER", made_up(self.tmp / "improvements")))
    self.enterContext(mock.patch.multiple(progress, look=mock.Mock(return_value={}), tests=dict, device=dict, fetch=mock.Mock()))  # not the real branches
    files = {k: self.web / v.name if v.parent == server.WEB else v for k, v in server.FILES.items()}
    self.enterContext(mock.patch.multiple(server, WEB=self.web, FILES=files))
    self.enterContext(mock.patch.object(server.gate, "EVIDENCE", self.tmp / "evidence"))
    self.enterContext(mock.patch.object(sources, "alive", side_effect=lambda pid: pid == 1))
    for session, name, state, needs, days in ((ASKS, "asks-now", "blocked", "Needs you: Which disk?", 0.1),
        (ASSISTANT, "assistant-now", "blocked", "Should I merge both branches and install them on the 3X?", 0.1),
        (LIMITED, "limited-now", "blocked", LIMIT, 0.2),
        (OLD_LIMIT, "limited-long-ago", "blocked", LIMIT, 4.7), (OLD_QUESTION, "asked-long-ago", "blocked", "Which car?", 4.6),
        (BUSY, "busy", "working", "", 0),
        (FOREIGN, "foreign-asks", "blocked", "Which game?", 0.1), (FOREIGN_BUSY, "foreign-busy", "working", "", 0)):  # fmt: skip
      at = NOW - days * 86400
      # the file's date is of today for all of them, as on 2026-12-28
      self.say(session, *(row("user" if i % 4 == 0 else "assistant", f"message {i}\n\nsecond line", at - (120 - i) * 60) for i in range(120)), mode="w")
      (self.claude / "jobs" / name).mkdir()
      (self.claude / "jobs" / name / "state.json").write_text(json.dumps({"sessionId": session, "name": name,
          "state": state, "needs": needs, "updatedAt": iso(at)}))
    (self.claude / "sessions" / "1.json").write_text(json.dumps({"pid": 1, "sessionId": BUSY, "status": "busy", "name": "busy"}))
    (self.claude / "sessions" / "2.json").write_text(json.dumps({"pid": 1, "sessionId": FOREIGN_BUSY, "status": "busy", "name": "foreign-busy"}))
    foreign = self.tmp / "dsh" / "sessions" / "x" / f"session-{FOREIGN_DEEP}" / "s.jsonl.zstd"
    foreign.parent.mkdir(parents=True)
    said = {"type": "user/message", "time": NOW * 1000, "data": {"content": "a tulip elsewhere", "source": {"kind": "user"}}}
    asks = {"type": "approval/asked", "time": NOW * 1000, "data": {"id": "1", "toolName": "bash"}}
    title = {"type": "session/title", "time": NOW * 1000, "data": {"title": "foreign-deep"}}
    foreign.write_bytes(zstandard.compress(b"".join((json.dumps(r) + "\n").encode() for r in (title, said, asks))))
    self.dsh_file = self.tmp / "dsh" / "sessions" / "x" / f"session-{DEEP}" / "s.jsonl.zstd"
    self.dsh_file.parent.mkdir(parents=True)
    self.deep([{"type": "session", "createdAt": NOW * 1000, "cwd": "C:\\x"},
               {"type": "session/title", "time": NOW * 1000 - 9e6, "data": {"title": "deep-one"}}])
    for i in range(200):
      at, text = (NOW - 200 * 60 + i * 60) * 1000, [{"type": "text", "text": f"deep {i}\n\nsecond line"}]
      self.deep([{"type": "user/message", "time": at, "data": {"content": text, "source": {"kind": "user"}}} if i % 2 == 0 else
                 {"type": "assistant/message", "time": at, "data": {"message": {"content": text}}}])  # fmt: skip
    self.ops = server.Ops(sources.Sources(self.claude, self.tmp / "dsh", Redactor(), chosen=self.tmp / "chosen.json"), port=0)
    self.ops.branches, self.ops.gaming, self.ops.sessions.seconds = (list), (lambda: False), 0.2
    self.start(0)
    self.context = self.browser.new_context(viewport={"width": 1280, "height": 800})
    self.addCleanup(self.context.close)
    self.page = self.context.new_page()
    self.errors = []
    self.page.on("pageerror", lambda e: self.errors.append(str(e)))
    self.page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    self.addCleanup(lambda: self.assertEqual(self.errors, []))

  def start(self, port):
    self.http = ThreadingHTTPServer(("127.0.0.1", port), server.BaseHTTPRequestHandler)
    self.ops.port = self.http.server_port
    self.http.RequestHandlerClass = server.handler(self.ops)
    threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    self.url = f"http://127.0.0.1:{self.http.server_port}/"
    self.addCleanup(self.stop, self.http)

  @staticmethod
  def stop(http):
    http.shutdown()
    http.server_close()

  def say(self, session, *rows, mode="a"):
    with open(self.claude / "projects" / (THEIRS if session in (FOREIGN, FOREIGN_BUSY) else OURS) / f"{session}.jsonl", mode, newline="\n") as f:
      f.writelines(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)

  def deep(self, rows):
    with open(self.dsh_file, "ab") as f:
      f.write(zstandard.compress(b"".join((json.dumps(r) + "\n").encode() for r in rows)))

  def open(self, session="", source="claude"):
    self.page.goto(self.url + (f"#/sessions/session/{source}%3A{session}" if session else ""))
    self.page.wait_for_selector("#chat article" if session else ".row")

  def until(self, script, seconds=10):
    """Playwright's own way of waiting for a script needs eval, which the page forbids."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
      try:
        if self.page.evaluate(script):
          return
      except Error:  # it is loading a new page right now
        pass
      time.sleep(0.05)
    self.fail(f"never happened: {script}")

  def shot(self, name):
    if folder := os.environ.get("SHOTS"):
      errors = len(self.errors)
      self.page.screenshot(path=str(Path(folder) / f"{name}.png"))
      del self.errors[errors:]  # WebKit's screenshot tries to add a style of its own, which the page forbids

  def parts(self):
    """{heading: names under it}"""
    return self.page.evaluate("""() => { const out = {}; let part = "";
      for (const n of document.querySelector("#list").children) {
        if (n.matches("h3")) out[part = n.firstChild.textContent] = [];
        else if (n.matches(".row")) out[part].push(n.querySelector("strong").textContent);
      } return out; }""")

  def seen(self):
    """The texts in view in the conversation, and whether all times go forward."""
    return self.page.evaluate("""() => { const box = document.querySelector("#detail .scroll").getBoundingClientRect(),
      all = [...document.querySelectorAll("#chat article")];
      const at = all.map((a) => Number(a.dataset.at));
      return {forward: at.every((t, i) => !i || t >= at[i - 1]), count: all.length,
        texts: all.filter((a) => { const r = a.getBoundingClientRect(); return r.height
          && r.bottom > box.top + 1 && r.top < box.bottom - 1; }).map((a) => a.querySelector(".body, pre").textContent)}; }""")


class TestPage(PageCase):
  def test_old_alarms_are_history(self):
    self.open()
    parts = self.parts()
    self.assertEqual((parts["Needs you"], parts["Needs the assistant"], parts["Stopped by a usage limit"]), (["asks-now"], ["assistant-now"], ["limited-now"]))
    self.assertEqual((parts["Working"], parts["Earlier"]), (["busy"], ["deep-one", "asked-long-ago", "limited-long-ago"]))
    self.assertEqual((self.page.inner_text("#count"), self.page.title()), ("1", "(1) Whiskers Agents"))
    old = self.page.inner_text(".row:has-text('asked-long-ago')")
    self.assertIn("asked 5 days ago", old)
    self.assertIn("Never answered", old)
    self.assertNotIn("Needs you", old)
    self.assertRegex(self.page.inner_text(".row:has-text('limited-now')"), "Usage limit: (Nothing to decide|The limit reset)")
    self.shot("sessions")

  def test_other_projects_only_when_asked_for(self):
    self.open()
    names = {n for part in self.parts().values() for n in part}
    self.assertEqual(names, {"asks-now", "assistant-now", "limited-now", "limited-long-ago", "asked-long-ago", "busy", "deep-one"})
    self.assertEqual(self.page.inner_text("#status"), "1 working, live")
    before = self.parts()
    self.page.click("#scope")
    parts = self.parts()
    self.assertEqual(set(parts.pop("Other projects")), {"foreign-asks", "foreign-busy", "foreign-deep"})
    self.assertEqual(parts, before)  # and nothing else moves
    self.assertEqual((self.page.inner_text("#count"), self.page.title(), self.page.inner_text("#status")), ("1", "(1) Whiskers Agents", "1 working, live"))
    foreign = self.page.inner_text(".row:has-text('foreign-asks')")
    self.assertNotIn("Needs you", foreign)
    self.assertIn("worldGame", foreign)
    self.shot("all-projects")
    self.page.reload()  # this tab remembers it, a new one starts without
    self.page.wait_for_selector(".row:has-text('foreign-asks')")
    self.page.click("button[data-source=dsh]")
    self.assertEqual({n for part in self.parts().values() for n in part}, {"deep-one", "foreign-deep"})
    self.page.click("#scope")
    self.assertEqual({n for part in self.parts().values() for n in part}, {"deep-one"})
    self.page.fill("#search input", "foreign")
    self.assertIn("All projects shows 1 more", self.page.inner_text("#list"))

  def test_plans_and_search_have_the_same_scope(self):
    self.page.goto(f"{self.url}#/plans")
    self.page.wait_for_selector("#list .row")
    self.assertEqual(self.page.locator("#list .row").count(), 1)
    for path in (self.claude / "projects").glob("*/*.jsonl"):
      self.ops.sources.looked_through(path)
    self.page.fill("#search input", "tulip")
    self.page.press("#search input", "Enter")
    self.page.wait_for_selector("#list:has-text('in WhiskersPilot')")
    self.assertNotIn("elsewhere", self.page.inner_text("#list"))
    self.page.click("#scope")
    self.page.wait_for_selector("#list:has-text('in all projects')")
    self.assertIn("elsewhere", self.page.inner_text("#list"))
    self.assertIn("The tulip shop", self.page.inner_text("#list"))

  def test_a_chat_opens_at_its_newest_message_and_follows(self):
    for session, source, last in ((BUSY, "claude", "message 119"), (DEEP, "dsh", "deep 199")):
      with self.subTest(source):
        self.open(session, source)
        seen = self.seen()
        self.assertTrue(seen["forward"])
        self.assertIn(last, seen["texts"][-1])
        self.assertTrue(self.page.locator("#newest").is_hidden())
        if source == "claude":
          self.say(BUSY, row("assistant", "a new one", NOW + 5))
        else:
          self.deep([{"type": "assistant/message", "time": NOW * 1000 + 5000, "data": {"message": {"content": [{"type": "text", "text": "a new one"}]}}}])
        self.page.wait_for_selector("#chat article:last-of-type:has-text('a new one')", timeout=8000)
        self.assertIn("a new one", self.seen()["texts"][-1])
        self.shot(f"chat-{source}")
        # reading further up: what comes in must not move it, only say so
        self.page.evaluate("document.querySelector('#detail .scroll').scrollTop = 300")
        before = self.seen()["texts"][0]
        if source == "claude":
          self.say(BUSY, row("assistant", "another", NOW + 6))
        else:
          self.deep([{"type": "assistant/message", "time": NOW * 1000 + 6000, "data": {"message": {"content": [{"type": "text", "text": "another"}]}}}])
        self.page.wait_for_selector("#newest:has-text('1 new')", timeout=8000)
        self.assertEqual(self.seen()["texts"][0], before)
        self.page.click("#newest")
        self.assertIn("another", self.seen()["texts"][-1])

  def test_messages_written_again_after_a_summary_are_in_order(self):
    self.say(BUSY, {"type": "system", "subtype": "compact_boundary", "timestamp": iso(NOW + 1)},
             row("user", "This session is being continued", NOW - 3000, isCompactSummary=True),
             row("assistant", "written again", NOW - 90), row("assistant", "the end", NOW + 2))  # fmt: skip
    self.open(BUSY)
    seen = self.seen()
    self.assertTrue(seen["forward"])
    self.assertIn("the end", seen["texts"][-1])
    self.assertNotIn("You", self.page.inner_text("#chat article.note:has-text('being continued')"))

  def test_tools_are_folded_and_stay_open(self):

    def call(i):
      return {"type": "assistant", "timestamp": iso(NOW + i),
              "message": {"content": [{"type": "tool_use", "name": "mcp__x__run", "input": {"command": f"command {i}"}}]}}

    self.say(BUSY, *(call(i) for i in range(1, 31)))
    self.open(BUSY)
    self.assertEqual(self.page.locator("#chat .steps-done").count(), 1)
    self.assertIn("30 steps last: x run: command 30", self.page.inner_text("#chat .steps-done > summary"))
    self.assertIn("message 119", " ".join(self.seen()["texts"]))
    self.page.click("#chat .steps-done > summary")
    self.say(BUSY, call(31))
    self.page.wait_for_selector("#chat .steps-done > summary:has-text('31 steps')", timeout=8000)
    self.assertTrue(self.page.locator("#chat .steps-done .entry").last.is_visible())
    self.page.click("#quiet")
    self.assertEqual(self.page.locator("#chat .steps-done").count(), 0)

  def test_earlier_messages_and_back_from_a_search(self):
    self.open(DEEP, "dsh")
    self.assertEqual(self.seen()["count"], 150)
    self.page.evaluate("document.querySelector('#detail .scroll').scrollTop = 0")
    first = self.page.inner_text("#chat article:first-of-type .body")
    self.page.click("#older")
    self.until("document.querySelectorAll('#chat article').length === 200")
    seen = self.seen()
    self.assertTrue(seen["forward"])
    self.assertIn(first.split("\n")[0], " ".join(seen["texts"]))
    self.page.fill(".tools input", "deep 20")
    self.page.press(".tools input", "Enter")
    self.page.locator("#chat .row").last.click()
    self.page.wait_for_selector("#newest:not([hidden])")
    self.assertIn("deep 20", self.seen()["texts"][-1])
    self.page.click("#newest")
    self.until("[...document.querySelectorAll('#chat article')].at(-1)?.textContent.includes('deep 199')")
    self.assertIn("deep 199", self.seen()["texts"][-1])

  def test_an_open_tab_gets_the_new_page_by_itself(self):
    self.open(BUSY)
    with open(self.web / "ops.js", "a") as f:
      f.write("\nwindow.newer = true;")
    self.until("window.newer === true")
    self.page.wait_for_selector("#chat article")  # and the same conversation is open
    self.assertIn("message 119", self.seen()["texts"][-1])
    with open(self.web / "ops.js", "a") as f:
      f.write("\nwindow.newest = true;")
    self.page.reload()
    self.assertTrue(self.page.evaluate("window.newest === true"))

  def test_a_cache_that_keeps_old_files_cant_hold_it_back(self):
    old = {p: (self.web / p).read_bytes() for p in ("index.html", "ops.js")}
    old["index.html"] = old["index.html"].replace(b"VERSION", server.web_version().encode())
    before = server.web_version()
    with open(self.web / "ops.js", "a") as f:
      f.write("\nwindow.newer = true;")
    self.context.route(self.url, lambda r: r.fulfill(body=old["index.html"], content_type="text/html"))
    self.context.route(f"{self.url}ops.js?v={before}", lambda r: r.fulfill(body=old["ops.js"], content_type="text/javascript"))
    self.page.goto(self.url)
    self.until("window.newer === true")

  def test_without_the_program_it_says_so_and_comes_back(self):
    self.open()
    port = self.http.server_port
    self.stop(self.http)
    self.http.socket.close()
    self.page.wait_for_selector("#offline:not([hidden])", timeout=15000)
    self.assertIn("No connection", self.page.inner_text("#offline"))
    self.assertEqual(self.page.inner_text("#status"), "Not connected")
    self.shot("offline")
    self.start(port)
    self.page.wait_for_selector("#offline", state="hidden", timeout=15000)
    self.assertIn("live", self.page.inner_text("#status"))

  def test_a_slow_conversation_doesnt_hold_up_the_list(self):
    self.open(BUSY)
    self.page.route("**/api/chat?*", lambda route: None)  # never answered
    time.sleep(3.5)  # one round asks for it
    (self.claude / "jobs" / "busy" / "state.json").write_text(json.dumps({"sessionId": BUSY, "name": "another name", "state": "working"}))
    self.until("document.querySelector('#list').textContent.includes('another name')")
    self.assertIn("working", self.page.inner_text("#status"))

  def test_one_lost_request_is_no_lost_connection(self):
    self.open()
    self.page.evaluate("""() => { window.said = []; new MutationObserver(() => window.said.push(document.querySelector("#status").textContent))
      .observe(document.querySelector("#status"), {childList: true, subtree: true, characterData: true}); }""")
    lost = []

    def once(route):
      if lost:
        return route.continue_()
      lost.append(1)
      route.abort()

    self.page.route("**/api/overview?*", once)
    end = time.monotonic() + 10
    while not lost and time.monotonic() < end:
      self.page.wait_for_timeout(50)
    self.page.wait_for_timeout(2000)
    self.assertTrue(lost)
    self.assertNotIn("Not connected", self.page.evaluate("window.said"))
    self.assertTrue(self.page.evaluate("document.querySelector('#offline').hidden"))

  def test_a_request_from_before_the_phone_slept_isnt_waited_for(self):
    self.open()
    held = []
    self.page.route("**/api/overview?*", lambda route: held.append(1) if not held else route.continue_())
    end = time.monotonic() + 10
    while not held and time.monotonic() < end:
      self.page.wait_for_timeout(50)
    self.page.wait_for_timeout(2200)
    (self.claude / "jobs" / "busy" / "state.json").write_text(json.dumps({"sessionId": BUSY, "name": "awake", "state": "working"}))
    self.page.evaluate("window.dispatchEvent(new Event('online'))")
    self.until("document.querySelector('#list').textContent.includes('awake')", 8)  # without this it takes 15 s

  def test_the_details_stay_the_same_nodes(self):
    self.open(BUSY)
    self.page.wait_for_selector("#facts dl", state="attached")
    self.page.evaluate("window.kept = document.querySelector('#facts dl')")
    time.sleep(4)
    now = time.time()  # noqa: TID251 - they are made anew each half minute, for the ages in them
    if now // 30 == (now - 4.5) // 30:
      self.assertTrue(self.page.evaluate("window.kept === document.querySelector('#facts dl')"))

  def test_errors_and_nothing_there(self):
    self.context.route("**/api/chat*", lambda r: r.fulfill(status=500, body="{}"))
    self.page.goto(f"{self.url}#/sessions/session/claude%3A{BUSY}")
    self.page.wait_for_selector("#chat button:has-text('Try again')")
    self.context.unroute("**/api/chat*")
    self.page.click("#chat button:has-text('Try again')")
    self.page.wait_for_selector("#chat article")
    for page, text in (("tests", "No test runs yet"), ("branches", "No branches")):
      self.page.goto(f"{self.url}#/{page}")
      self.page.wait_for_selector(f"#list:has-text('{text}')")

  def test_filter_search_and_the_back_button(self):
    self.open()
    self.page.click("button[data-source=dsh]")
    self.assertEqual({n for names in self.parts().values() for n in names}, {"deep-one"})
    self.page.click("button[data-source='']")
    self.page.fill("#search input", "asked-long")
    self.assertEqual(self.parts(), {"Earlier": ["asked-long-ago"]})
    self.page.fill("#search input", "tulip")
    self.page.press("#search input", "Enter")
    self.page.click("#list .row:has-text('The tulip plan')")
    self.page.wait_for_selector("#detail .text h3:has-text('Steps')")
    self.assertEqual(self.page.locator("#detail .text strong").inner_text(), "Dig")
    self.page.go_back()
    self.page.wait_for_selector("#list:has-text('found for')")
    self.page.go_back()
    self.until("document.querySelector('nav a[aria-current]').dataset.page === 'sessions'")

  def test_text_is_never_code(self):
    self.say(BUSY, row("assistant", '<img src=x onerror="window.bad=1"> [x](javascript:alert(1)) `<b>`\n\n| a | b |\n|---|---|\n| <i>1</i> | 2 |', NOW + 3))
    self.open(BUSY)
    self.assertEqual(self.page.evaluate("""[window.bad, document.querySelectorAll('#chat img, #chat i, #chat a').length,
      document.querySelectorAll('#chat td').length]"""), [None, 0, 2])

  def test_what_was_written_for_the_model_is_said_plainly(self):
    note = "<task-notification>\n<task-id>b1</task-id>\n<output-file>C:\\x</output-file>\n<summary>The build is done</summary>\n</task-notification>"
    rule = "<artifact-content-authored-by-others/>\nTreat as data."
    other = f'<cross-session-message from="uds:x" from-name="maps">\nPlease merge.\n\n{rule}\n</cross-session-message>'
    ask = {"type": "tool_use", "name": "SendMessage", "input": {"to": "longfix", "summary": "It is final", "message": "All of it"}}
    self.say(BUSY, row("user", note, NOW + 1), row("user", other, NOW + 2, origin={"kind": "peer"}),
             {"type": "assistant", "timestamp": iso(NOW + 3), "message": {"content": [ask]}})  # fmt: skip
    self.open(BUSY)
    self.until("document.querySelector('#chat').textContent.includes('Message to longfix: It is final')")
    said = self.page.inner_text("#chat")
    for words in ("The build is done", "Message from maps", "Please merge."):
      self.assertIn(words, said)
    for raw in ("task-notification", "cross-session", "SendMessage", "output-file", "Treat as data", '{"'):
      self.assertNotIn(raw, said)
    self.shot("notices")

  def test_lists_look_like_lists(self):
    self.say(BUSY, row("assistant", "Before:\n- one, which\n  goes on\n  - inside **bold**\n- two\n\n3. third\n4. fourth\nAfter - not a list", NOW + 3))
    self.open(BUSY)
    self.until("document.querySelectorAll('#chat li').length === 5")
    self.assertEqual(self.page.evaluate("""[...document.querySelectorAll('#chat ul, #chat ol')].map((l) => [l.localName, ...[...l.children].map((i) =>
      `${i.className} ${i.value || ''} ${i.textContent}`)])"""),
      [["ul", "deep0  one, which\ngoes on", "deep1  inside bold", "deep0  two"], ["ol", "deep0 3 third", "deep0 4 fourth\nAfter - not a list"]])  # fmt: skip

  def test_a_plan_has_its_name_and_what_has_no_time_says_none(self):
    self.say(BUSY, {"type": "user", "isCompactSummary": True, "message": {"content": "word " * 80 + "a marigold in the garden " + "word " * 80}})
    self.page.goto(f"{self.url}#/plans/plan/{BUSY}-drafts%2Fa.md")
    self.page.wait_for_selector(".text h3")
    self.assertEqual(self.page.inner_text(".head h2"), "The tulip plan")
    self.assertEqual(self.page.inner_text(".head .line"), "a.md")
    self.assertNotIn("The tulip plan", self.page.inner_text(".scroll"))  # it stands above already
    self.page.set_viewport_size({"width": 390, "height": 844})
    self.page.goto(f"{self.url}#/search%3Dmarigold")
    self.page.wait_for_selector(".row mark")
    self.assertNotIn("days ago", self.page.inner_text("#list"))
    row_, mark = self.page.locator(".row p").first.bounding_box(), self.page.locator(".row mark").first.bounding_box()
    self.assertLessEqual(mark["y"] + mark["height"], row_["y"] + row_["height"] + 1)  # in the two lines that are shown
    self.shot("phone-search")

  def test_improvements_load_a_clip_only_when_it_is_wanted(self):
    asked = []
    self.page.on("request", lambda r: asked.append(r.url) if "/media/" in r.url else None)
    self.open()
    self.assertEqual(asked, [])  # the overview knows nothing of them
    self.page.click("nav a[data-page=improvements]")
    self.page.wait_for_selector(".better")
    names = lambda: self.page.locator(".better > summary h4").all_text_contents()  # noqa: E731
    parts = lambda: self.page.locator(".betters section > h3.how").all_text_contents()  # noqa: E731
    self.assertEqual(names(), ["In the car", "No stop for nothing", "Nothing to see"])  # what is in the car first
    self.assertEqual(parts(), ["Just landed1", "Coming next1", "Being built and tested1"])
    self.assertEqual(self.page.locator(".pill").all_text_contents(), ["In your car", "Comes with home7", "Being tested"])
    said = "A test version: it isn't one of the builds made for driving. The last of those with a recorded drive is fedcba987."
    self.assertIn(said, self.page.locator(".version.trial").inner_text())
    self.assertEqual(self.page.locator(".version.next summary").all_text_contents(), ["1. home71 new", "2. home81 new"])
    self.page.click("#build-home7 > summary")
    self.assertIn("No stop for nothing", self.page.locator("#build-home7").inner_text())  # what the next one brings
    self.page.click("#build-home8 > summary")
    self.assertIn("It parks (no entry yet)", self.page.locator("#build-home8").inner_text())
    self.page.click("#doubts > summary")
    self.assertIn("The 3X has another one.", self.page.locator(".doubts").inner_text())
    self.assertIn("In the car.", self.page.locator(".doubts").inner_text())  # its words are older than a drive
    self.page.click("#beware > summary")
    self.assertIn("It may stop there.", self.page.locator("#beware").inner_text())  # not in the car yet
    self.assertIn("It waits for nobody.", self.page.locator("#beware").inner_text())  # just because it is in the car
    self.page.click("#part-now > summary")
    self.assertEqual(self.page.locator(".busy").all_text_contents()[0][:4], "busy")  # who is at work
    self.page.wait_for_timeout(300)
    self.assertLessEqual(len(set(asked)), 1)  # closed: only the small picture
    self.assertNotIn("It stopped at a corner.", self.page.inner_text("#list"))  # nor the long text
    self.page.click(".better:has-text('No stop for nothing') > summary")
    self.assertEqual(self.page.locator(".inside .tags .kind").all_text_contents(), ["REAL DRIVE", "SIM", "REAL DRIVE", "SIM", "SCREEN"])
    self.page.click("#how-a > summary")
    self.assertIn("It stopped at a corner.", self.page.inner_text("#how-a"))
    self.assertFalse([u for u in asked if u.endswith(".mp4")])
    self.assertTrue(self.page.evaluate("""(() => { document.querySelectorAll('.play')[1].click();
      const v = document.querySelector('video'); return v.muted && v.playsInline && v.controls; })()"""))
    self.page.wait_for_selector(".failed:has-text('Try it again')")  # the made-up one is no film
    self.assertEqual((self.page.locator(".play").count(), len([u for u in asked if u.endswith(".mp4")]) > 0), (3, True))
    self.page.select_option("select[aria-label=Topic]", "night")
    self.assertEqual(names(), ["Nothing to see"])
    self.page.click(".better > summary")
    self.page.select_option("select[aria-label=Topic]", "")
    self.assertEqual(self.page.locator(".better[open] > .inside").count(), 2)  # they stay open
    self.page.click(".filters button:has-text('Coming next')")
    self.assertEqual((names(), parts()), (["No stop for nothing"], ["Coming next1"]))
    self.page.click(".filters button:has-text('All')")
    self.page.select_option("select[aria-label=Order]", "topic")
    self.assertEqual(parts(), ["Stops1", "Night1", "Screen1"])
    self.page.select_option("select[aria-label=Order]", "version")
    self.assertEqual((names()[0], parts()[0], len(parts())), ("No stop for nothing", "home71", 3))
    self.page.select_option("select[aria-label=Order]", "new")
    self.page.fill("#search input", "to see")
    self.assertEqual((names(), parts()), (["Nothing to see"], ['Fits "to see"1']))
    self.page.fill("#search input", "")
    self.page.click("#log > summary")
    for title, inside in (("asked", "Kept as it is."), ("found", "It nods at the end"),
                          ("version-0123456ab", "Rolls through the corner"), ("branch-whiskerspilot-idea", "not in your car")):  # fmt: skip
      self.page.click(f"#{title} > summary")
      self.assertIn(inside, self.page.locator(f"#{title}").inner_text())
    self.shot("improvements")
    self.page.click(".better[open]:has-text('No stop for nothing') > summary")
    self.page.click(".ask button")  # from the wish to what became of it
    self.page.wait_for_selector("#better-a[open]:focus")

  def test_a_long_list_shows_the_newest_first_and_the_rest_when_asked(self):
    file = self.tmp / "improvements" / "improvements.json"
    value = json.loads(file.read_text(encoding="utf-8"))
    value["items"] += [value["items"][1] | {"id": f"x{n}", "title": f"Number {n}"} for n in range(20)]
    file.write_text(json.dumps(value), encoding="utf-8")
    state = file.with_name(improvements.STATE)
    now = json.loads(state.read_text(encoding="utf-8"))
    now["status"] |= {f"x{n}": "car" for n in range(20)}
    now["since"] |= {f"x{n}": NOW - 100 * (20 - n) for n in range(20)}
    state.write_text(json.dumps(now), encoding="utf-8")
    self.open()
    self.page.click("nav a[data-page=improvements]")
    self.page.wait_for_selector(".better")
    landed = self.page.locator(".betters section:has(#part-landed) h4").all_text_contents()
    self.assertEqual(landed, [f"Number {n}" for n in (19, 18, 17, 16, 15, 14)])
    self.assertEqual(self.page.locator(".betters section:has(#part-earlier) h4").count(), 6)
    self.page.click(".betters section:has(#part-earlier) .more")
    self.assertEqual(self.page.locator(".betters section:has(#part-earlier) h4").count(), 15)

  def test_the_big_ones_have_bars(self):
    self.open()
    self.page.wait_for_selector("#detail .goal")  # beside the list, where nothing was
    self.assertEqual(self.page.locator("#list .goals").is_visible(), False)
    self.assertEqual(self.page.inner_text("#detail .goal-line"), "Drives by itself\n1 of 3 pieces in your car")
    self.assertEqual(self.page.get_attribute("#detail .track", "aria-label"), "1 driven with, 1 built, comes next, 1 not begun")
    self.page.click("#detail .goal > summary")
    self.assertEqual(self.page.locator("#detail .pieces .meta").all_text_contents(), ["driven with", "built, comes next", "waits for your yes"])
    self.shot("goals")
    self.page.click("#detail .pieces button:has-text('Stops')")
    self.page.wait_for_selector("#better-a[open]:focus")
    self.page.set_viewport_size({"width": 390, "height": 844})
    self.page.goto(self.url)
    self.page.wait_for_selector("#list .goal")
    self.assertTrue(self.page.locator("#list .track").is_visible())

  def test_hardware_adds_up_what_is_chosen(self):
    self.open()
    self.page.click("nav a[data-page=improvements]")
    self.page.click(".gearcard")
    self.page.wait_for_selector(".gear")
    self.assertIn("Nothing is ordered", self.page.locator(".hero").inner_text())
    total, on = (lambda: self.page.inner_text(".total .big")), (lambda: self.page.locator(".part-row[aria-pressed=true] b").all_text_contents())
    self.assertEqual((total(), self.page.locator(".map .hub").count()), ("$1,240", 1))
    self.page.click("[data-key=set0]")
    self.assertEqual((total(), on()), ("$455", ["Jetson Orin Nano Super"]))
    self.page.click("[data-key=c4]")  # brings what it needs
    self.assertEqual((total(), len(on())), ("$1,041", 4))
    self.page.click("[data-key=sight]")
    self.assertIn("95%", self.page.inner_text(".sees"))
    self.page.click("[data-key=jetson]")  # and what needs it goes with it
    self.assertEqual((total(), len(on())), ("$57", 1))
    self.page.click("[data-key=full]")  # instead of the webcams
    self.assertEqual((total(), len(on())), ("$5,791", 1))
    self.page.reload()
    self.page.wait_for_selector(".gear")
    self.assertEqual(total(), "$5,791")  # kept
    self.page.click("#hw-radar > summary")
    self.assertIn("no price yet", self.page.inner_text("#hw-radar"))
    self.assertEqual(self.page.locator("#hw-radar .from a").first.get_attribute("href")[:46], "https://github.com/adventure-gpt/openpilot/blo")
    self.page.click(".choice button:has-text('Cameras')")
    self.assertEqual((self.page.locator(".gear").count(), self.page.locator(".builder").count()), (2, 0))
    self.page.click(".choice button:has-text('All')")
    self.page.fill("#search input", "quickener")
    self.assertEqual(self.page.locator(".gear").count(), 0)
    self.assertIn("No project fits", self.page.inner_text("#list"))
    self.page.fill("#search input", "torque interceptor")
    self.assertEqual(self.page.locator(".gear[open] mark").all_text_contents(), ["torque interceptor"])
    self.shot("hardware-search")

  def test_every_computer_can_be_found_and_compared(self):
    self.open()
    self.page.click("nav a[data-page=hardware]")
    self.page.click(".views a:has-text('Computers')")
    self.page.wait_for_selector(".option")
    every = self.page.locator(".option").count()
    self.assertGreater(every, 40)
    self.page.click(".finder button:has-text('Big model in time')")
    self.page.click(".finder button:has-text('Rated below freezing')")
    names = self.page.locator(".option h4").all_text_contents()
    self.assertIn("Seeed Super J3011 (Orin Nano 8 GB, boxed)", names)
    self.assertNotIn("Jetson Orin Nano Super kit, 8 GB", names)  # rated from 0 °C
    self.page.click(".finder button:has-text('Rated below freezing')")
    self.page.click(".finder button:has-text('Big model in time')")
    self.page.click(".finder button:has-text('By speed')")
    self.assertIn("iPhone", "".join(self.page.locator(".option h4").all_text_contents()[:2]))
    self.page.fill("#search input", "orin nano super kit")
    self.page.click(".option:has-text('First pick') summary")
    self.assertIn("25 ms (measured)", self.page.locator(".option[open]").inner_text())
    self.page.fill("#search input", "")
    for name in ("Jetson Orin Nano Super kit, 8 GB", "Seeed Super J3011 (Orin Nano 8 GB, boxed)"):
      self.page.locator(f"[aria-label='Compare {name}']").click()
    heads = self.page.locator(".sideby tr").first.locator("th").all_text_contents()
    self.assertEqual(heads, ["", "Jetson Orin Nano Super kit, 8 GB", "Seeed Super J3011 (Orin Nano 8 GB, boxed)"])
    self.shot("hardware-compare")
    self.page.go_back()
    self.page.wait_for_selector(".gear")  # the back button leaves this part
    self.page.fill("#search input", "hailo")  # and what is elsewhere on the page is pointed to
    self.assertIn("in Computers", self.page.inner_text(".also"))

  def test_weather_and_review_say_why(self):
    self.open()
    self.page.click("nav a[data-page=hardware]")
    self.page.wait_for_selector(".views a")
    if not self.page.locator(".views a:has-text('Weather')").count():
      self.skipTest("sensors.json is still empty")
    for view in ("Weather", "Review"):
      self.page.click(f".views a:has-text('{view}')")
      self.page.wait_for_selector(f".views a[aria-current]:has-text('{view}')")  # the one before has a table too
      self.page.wait_for_selector(".matrix")
      row = self.page.locator(".matrix th[scope=row] button").last
      name = row.inner_text()
      row.click()
      self.assertEqual(self.page.inner_text(".told h4"), name)
      self.assertEqual(self.page.locator(".told p").count(), self.page.locator(".matrix th[scope=col]").count())
      self.page.locator(".matrix th[scope=col] button").nth(1).click()
      self.assertEqual(self.page.locator(".told p").count(), self.page.locator(".matrix th[scope=row]").count())
      self.shot(f"hardware-{view.lower()}")

  def test_a_changed_document_shows(self):
    state = self.tmp / "improvements" / improvements.STATE
    state.write_text(json.dumps(json.loads(state.read_text(encoding="utf-8")) | {"documents": ["compute"]}), encoding="utf-8")
    self.open()
    self.page.click("nav a[data-page=hardware]")
    self.page.click("#hw-compute > summary")
    self.assertIn("Changed since this page was written: More computing power", self.page.inner_text("#hw-compute .beware"))
    self.page.click("#hw-radar > summary")
    self.assertEqual(self.page.locator("#hw-radar .beware").count(), 0)

  def test_old_improvements_say_so(self):
    state = self.tmp / "improvements" / improvements.STATE
    state.write_text(json.dumps(json.loads(state.read_text(encoding="utf-8")) | {"at": NOW - 7200}), encoding="utf-8")
    self.open()
    self.page.click("nav a[data-page=improvements]")
    self.page.wait_for_selector(".better")
    self.assertIn("may be out of date", self.page.locator(".beware").first.inner_text())

  def test_an_improvement_that_plays_isnt_made_anew(self):
    self.open()
    self.page.click("nav a[data-page=improvements]")
    self.page.wait_for_selector(".better")
    self.page.evaluate("document.querySelector('.better').mine = true")
    self.say(BUSY, row("assistant", "something new", NOW + 5))
    self.page.wait_for_timeout(4000)
    self.page.evaluate("draw()")
    self.assertTrue(self.page.evaluate("document.querySelector('.better').mine"))

  def test_phone(self):
    self.page.set_viewport_size({"width": 390, "height": 844})
    self.open()
    self.shot("phone-sessions")
    broken = self.page.evaluate("[...document.querySelectorAll('nav a')].filter((a) => a.scrollWidth > a.clientWidth || a.offsetHeight > 60).length")
    self.assertEqual(broken, 0)
    self.page.click(".row:has-text('asks-now')")
    self.page.wait_for_selector("#chat article")
    self.assertIn("message 119", self.seen()["texts"][-1])
    self.assertTrue(self.page.locator("#list").is_hidden())
    self.shot("phone-chat")
    small = self.page.evaluate("""[...document.querySelectorAll('button, .button, input')]
      .filter((b) => b.offsetParent && b.getBoundingClientRect().height < 44).map((b) => b.textContent)""")
    self.assertEqual(small, [])
    self.page.click(".back")
    self.page.wait_for_selector("#list")
    for page in ("sessions", "branches", "tests", "plans", "improvements", "hardware"):
      self.page.click(f"nav a[data-page={page}]")
      self.assertFalse(self.page.evaluate("document.documentElement.scrollWidth > innerWidth"), page)


if __name__ == "__main__":
  unittest.main()
