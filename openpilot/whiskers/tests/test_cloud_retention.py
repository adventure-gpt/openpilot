"""What WhiskersCloud gives up when it needs room, what it never does, and the copy of kept drives on the PC."""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import tarfile
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

try:
  from openpilot.tools.whiskers import keep_sync
  from openpilot.tools.whiskers.cloud import server, store
  from openpilot.whiskers.tests import cloud_media as made
except ImportError:  # on the server box
  import cloud_media as made  # ty: ignore[import-not-found]
  import keep_sync  # ty: ignore[import-not-found]
  import server  # ty: ignore[import-not-found]
  import store  # ty: ignore[import-not-found]

A, B, C, D = (f"0000000{i}--{x * 10}" for i, x in enumerate("abcd", 1))
MB = 1_000_000


class Cloud(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)
    self.free = 100 * store.GB
    self.time = 1_800_000_000.0
    patch = mock.patch.object(store, "now", lambda: self.time)
    patch.start()
    self.addCleanup(patch.stop)
    self.store = store.Store(self.folder / "cloud", 20 * MB, 0, free_space=lambda: self.free)

  def put(self, drive: str, rel: str, data: bytes | int, when: float = 1000, keep: bool = False) -> str:
    data = bytes([hash(rel) % 200 + 1]) * data if isinstance(data, int) else data
    sha = hashlib.sha256(data).hexdigest()
    left = [data]
    self.store.receive(drive, rel, len(data), sha, 0, len(data), lambda n: left.pop() if left else b"", when, keep)
    return sha

  def copy(self, drive: str, minute: int = 0, view: str = "road", size: int = MB) -> None:
    path = self.store.drives / drive / "view" / str(minute) / f"{view}.hd.h264"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"h" * size)

  def files(self, drive: str) -> list:
    return sorted(self.store.meta(drive).get("files", {}))

  def encoder_works(self) -> None:
    store.write_json(self.store.root / "encoder.json", {"at": self.time, "left": 1})


class Retention(Cloud):
  def test_originals_with_a_copy_go_first_the_oldest_first(self):
    for i, drive in enumerate((A, B)):
      self.put(drive, "0/qlog.zst", MB, 1000 + i)
      self.put(drive, "0/fcamera.hevc", 6 * MB, 1000 + i)
      self.copy(drive)
    self.put(C, "0/qlog.zst", 6 * MB, 3000)
    self.assertEqual(self.files(A), ["0/qlog.zst"])
    self.assertEqual(self.files(B), ["0/fcamera.hevc", "0/qlog.zst"])
    self.assertTrue((self.store.drives / A / "view" / "0" / "road.hd.h264").is_file())  # it can still be watched
    self.assertTrue(self.store.meta(A)["stripped"])

  def test_the_order(self):
    self.put(A, "0/qcamera.ts", MB, 1000)
    self.put(A, "0/fcamera.hevc", MB, 1000)
    self.put(A, "0/rlog.zst", MB, 1000)
    self.put(B, "record.json", json.dumps({"summary": {"meters": 0}}).encode(), 2000)
    self.put(B, "0/qcamera.ts", MB, 2000)
    self.put(B, "0/fcamera.hevc", MB, 2000)
    self.copy(B)
    self.put(C, "0/fcamera.hevc", MB, 500, keep=True)
    self.store.remove(D, "deleted")
    self.put_trash(D)
    steps = [(s[0], s[1]) for s in self.store.steps()]
    self.assertEqual(steps, [("trash", D), ("originals", B), ("uncopied", A), ("hd", B), ("logs", A), ("drives", B), ("drives", A)])

  def test_full_logs_dont_crowd_out_what_can_be_watched(self):
    for i, drive in enumerate((A, B, C)):
      self.put(drive, "0/rlog.zst", 3 * MB, 1000 * (i + 1))
      self.copy(drive, size=3 * MB)
    self.assertEqual([(s[0], s[1]) for s in self.store.steps()][:5], [("logs", A), ("logs", B), ("hd", A), ("hd", B), ("hd", C)])

  def put_trash(self, drive: str) -> None:
    folder = self.store.trash / drive
    folder.mkdir()
    store.write_json(folder / "meta.json", {"deleted": self.time, "files": {}, "durations": {}})

  def test_a_full_size_file_waits_for_the_copies_instead_of_deleting(self):
    self.encoder_works()
    self.put(A, "0/fcamera.hevc", 9 * MB, 1000)
    self.put(B, "0/fcamera.hevc", 8 * MB, 2000)
    with self.assertRaises(store.Refused) as refused:
      self.put(C, "0/fcamera.hevc", 5 * MB, 3000)
    self.assertEqual(refused.exception.status, 507)
    self.assertEqual((self.files(A), self.files(B)), (["0/fcamera.hevc"], ["0/fcamera.hevc"]))
    self.put(C, "0/qlog.zst", 5 * MB, 3000)  # a small file doesn't wait
    self.assertEqual((self.files(A), self.files(C)), ([], ["0/qlog.zst"]))

  def test_small_files_have_room_of_their_own(self):
    self.put(A, "0/fcamera.hevc", 17 * MB, 1000)
    self.store.set_keep(A, True)
    with self.assertRaises(store.Refused):
      self.put(B, "0/fcamera.hevc", 2 * MB, 2000)
    self.put(B, "0/qlog.zst", 2 * MB, 2000)
    self.assertEqual(self.files(B), ["0/qlog.zst"])

  def test_a_newer_drives_originals_go_before_an_older_drive(self):
    """What happened for days: with the cloud full of the newest drives' originals, all of which had copies, a small file of an older one took a whole drive."""
    self.encoder_works()
    for i, drive in enumerate((A, B, C)):
      self.put(drive, "0/qcamera.ts", MB // 10, 1000 * (i + 1))
    self.store.change(A, title="The first one", note="A note")
    for minute in range(5):
      self.put(C, f"{minute}/fcamera.hevc", 3 * MB, 3000)
      self.copy(C, minute, size=MB // 10)
    self.put(B, "0/fcamera.hevc", 3 * MB, 2000)  # an older one's, and the 3X still has more of it
    self.assertEqual(self.store.names(), [A, B, C])
    self.assertEqual(self.files(B), ["0/fcamera.hevc", "0/qcamera.ts"])
    self.assertEqual(self.files(C), ["0/qcamera.ts", "1/fcamera.hevc", "2/fcamera.hevc", "3/fcamera.hevc", "4/fcamera.hevc"])  # one was enough
    self.assertEqual(len(list((self.store.drives / C).glob("view/*/road.hd.h264"))), 5)
    self.put(A, "0/fcamera.hevc", 3 * MB, 1000)
    self.assertEqual((self.store.names(), self.store.meta(A)["title"], self.store.meta(A)["note"]), ([A, B, C], "The first one", "A note"))

  def test_a_full_size_file_never_takes_a_whole_drive(self):
    for i in range(20):
      self.put(f"000000{i + 10}--zzzzzzzzzz", "0/qcamera.ts", 850_000, 1000 + i)
    with self.assertRaises(store.Refused) as refused:
      self.put(C, "0/fcamera.hevc", MB, 5000)
    self.assertEqual((refused.exception.status, len(self.store.names())), (507, 20))
    self.store.clean()
    self.assertEqual(len(self.store.names()), 20)
    for minute in range(8):  # small ones do, in the end: the oldest drives, and what somebody called them stays known
      self.store.change("00000010--zzzzzzzzzz", title="The oldest") if minute == 0 else None
      self.put(C, f"{minute}/qcamera.ts", MB, 5000)
    self.assertNotIn("00000010--zzzzzzzzzz", self.store.names())
    self.assertIn("00000029--zzzzzzzzzz", self.store.names())
    self.assertEqual(store.read_json(self.store.root / "archive-names.json", {}), {"00000010--zzzzzzzzzz": {"title": "The oldest"}})

  def test_new_originals_go_on_when_everything_is_copies(self):
    """One file an hour got in at first: each waited for the copy of the one before, although the oldest drive's copies had to go anyway."""
    self.encoder_works()
    for minute in range(16):
      self.put(A, f"{minute}/qcamera.ts", MB // 100, 1000)
      self.copy(A, minute, size=MB)
    for minute in range(4):
      self.put(B, f"{minute}/fcamera.hevc", MB, 2000)
    self.assertEqual(len(self.files(B)), 4)
    self.assertEqual(len(self.files(A)), 16)
    left = len(list((self.store.drives / A).glob("view/*/road.hd.h264")))
    self.assertTrue(12 <= left < 16, left)
    self.put(B, "4/fcamera.hevc", MB, 2000)
    with self.assertRaises(store.Refused) as refused:  # that is enough of them, until they have copies
      self.put(B, "5/fcamera.hevc", MB, 2000)
    self.assertIn("compressed", str(refused.exception))

  def test_only_the_file_that_gave_way_isnt_sent_again(self):
    sha = self.put(A, "0/fcamera.hevc", 9 * MB, 1000)
    self.copy(A)
    self.put(B, "0/qlog.zst", 11 * MB, 2000)
    self.assertEqual(self.files(A), [])
    index = self.store.index()
    self.assertEqual((index["drives"][A], index["stripped"]), ({"0/fcamera.hevc": [9 * MB, sha]}, []))  # the 3X looks at the size
    self.assertTrue(self.store.offset(A, "0/fcamera.hevc", 9 * MB, sha)["done"])
    self.put(A, "1/fcamera.hevc", MB, 1000)  # the rest of the drive still comes
    self.assertEqual(self.files(A), ["1/fcamera.hevc"])
    self.store.set_keep(A, True)  # and now all of it is wanted
    self.assertEqual(sorted(self.store.index()["drives"][A]), ["1/fcamera.hevc"])
    self.assertFalse(self.store.offset(A, "0/fcamera.hevc", 9 * MB, sha)["done"])

  def test_a_drive_that_was_cleaned_up_by_an_older_version(self):
    self.put(A, "0/qlog.zst", 10, 1000)
    self.store.change(A, stripped=True)
    self.copy(A)  # its original is gone, and nobody noted which it was
    self.assertTrue(self.store.offset(A, "0/fcamera.hevc", 75 * MB, "a" * 64)["done"])
    self.assertEqual(self.store.index()["drives"][A]["0/fcamera.hevc"], [75 * MB, "a" * 64])  # so it is asked only once
    self.assertFalse(self.store.offset(A, "0/dcamera.hevc", 75 * MB, "b" * 64)["done"])  # this one never came, and there is no copy

  def test_kept_drives_leave_half_to_the_others(self):
    self.encoder_works()
    self.put(A, "0/fcamera.hevc", 6 * MB, 1000, keep=True)
    self.copy(A)
    with self.assertRaises(store.Refused) as refused:
      self.put(A, "1/fcamera.hevc", 5 * MB, 1000, keep=True)
    self.assertIn("PC", str(refused.exception))
    for minute in range(6):
      self.put(B, f"{minute}/fcamera.hevc", 5 * MB, 2000)  # each makes room for the next, once it has its copy
      self.copy(B, minute, size=MB // 10)
    self.assertEqual(self.files(A), ["0/fcamera.hevc"])
    self.assertEqual(len(list((self.store.drives / B).glob("view/*/road.hd.h264"))), 6)

  def test_small_files_get_in_when_kept_drives_fill_everything(self):
    self.store = store.Store(self.folder / "other", 20 * MB, 10 * MB, free_space=lambda: self.free)
    self.put(A, "0/fcamera.hevc", 9 * MB, 1000, keep=True)
    self.copy(A, size=11 * MB - MB // 10)
    for minute in range(5):
      self.put(B, f"{minute}/qcamera.ts", MB, 2000)
    self.store.clean()
    self.assertEqual((len(self.files(A)), len(self.files(B))), (1, 5))
    with self.assertRaises(store.Refused):  # there is an end to it
      self.put(B, "5/qcamera.ts", MB, 2000)
    with self.assertRaises(store.Refused):
      self.put(B, "0/fcamera.hevc", MB, 2000)

  def test_a_kept_drive_only_gives_up_what_the_pc_has(self):
    sha = self.put(A, "0/fcamera.hevc", 6 * MB, 1000, keep=True)
    self.put(A, "0/ecamera.hevc", 4 * MB, 1000)
    self.put(A, "0/qlog.zst", MB, 1000)
    self.copy(A, size=1000)
    self.copy(A, view="wide", size=1000)
    with self.assertRaises(store.Refused):
      self.put(B, "0/qlog.zst", 12 * MB, 2000)
    self.assertEqual(len(self.files(A)), 3)
    self.store.archived(A, {"0/fcamera.hevc": "0" * 64})  # not the same file
    with self.assertRaises(store.Refused):
      self.put(B, "0/qlog.zst", 12 * MB, 2000)
    self.store.archived(A, {"0/fcamera.hevc": sha})
    self.put(B, "0/qlog.zst", 12 * MB, 2000)
    self.assertEqual(self.files(A), ["0/ecamera.hevc", "0/qlog.zst"])
    self.assertIn(A, self.store.names())

  def test_a_kept_drive_survives_everything(self):
    self.put(A, "0/qcamera.ts", MB, 1, keep=True)
    for i in range(30):
      self.put(f"000000{i + 10}--zzzzzzzzzz", "0/qlog.zst", 3 * MB, 1000 + i)
    self.free = -(10**12)
    self.store.clean()
    self.assertEqual(self.files(A), ["0/qcamera.ts"])

  def test_hourly_cleaning_follows_the_quota_and_the_disk(self):
    for i, drive in enumerate((A, B, C)):
      self.put(drive, "0/fcamera.hevc", 5 * MB, 1000 + i)
      self.copy(drive, size=2 * MB)  # the copies push it over
    self.store.clean()
    self.assertEqual([self.files(d) for d in (A, B, C)], [[], ["0/fcamera.hevc"], ["0/fcamera.hevc"]])
    self.assertLessEqual(self.store.used(), self.store.quota)
    self.free = -1
    self.store.clean()  # somebody else filled the disk: full-size videos with a copy, but no drive
    self.assertEqual(self.store.names(), [A, B, C])
    self.assertEqual(self.files(B), [])

  def test_the_trash(self):
    self.put(A, "0/qlog.zst", MB, 1000, keep=True)
    self.store.remove(A, "deleted")
    self.assertEqual((self.store.names(), [n for n, _ in self.store.trashed()]), ([], [A]))
    with self.assertRaises(store.Refused):
      self.put(A, "0/qlog.zst", MB, 1000)
    self.store.restore(A)
    self.assertEqual((self.files(A), self.store.meta(A)["keep"]), (["0/qlog.zst"], True))
    self.store.remove(A, "deleted")
    self.time += store.TRASH_LIFE + 1
    self.store.clean()
    self.assertEqual(self.store.trashed(), [])
    with self.assertRaises(store.Refused):
      self.store.restore(A)

  def test_keeping_asks_for_the_originals_again(self):
    self.put(A, "0/fcamera.hevc", MB, 1000)
    self.store.change(A, stripped=True)
    self.store.set_keep(A, True)
    self.assertEqual((self.store.index()["stripped"], self.store.index()["keep"]), ([], [A]))

  def test_the_3x_and_the_viewer_agree_on_what_is_kept(self):
    self.put(A, "0/qlog.zst", 10, 1000)
    self.store.device_keeps([A])
    self.assertTrue(self.store.meta(A)["keep"])
    self.store.set_keep(A, False)
    self.store.device_keeps([A])  # nothing new there
    self.put(A, "1/qlog.zst", 10, 1000, keep=True)
    self.assertFalse(self.store.meta(A)["keep"])
    self.store.device_keeps([])
    self.store.device_keeps([A])
    self.assertTrue(self.store.meta(A)["keep"])

  def test_damage_is_found_and_asked_for_again(self):
    self.put(A, "0/qlog.zst", MB, 1000)
    self.put(A, "0/rlog.zst", MB, 1000)
    path = self.store.drives / A / "files" / "0" / "rlog.zst"
    path.write_bytes(bytes([path.read_bytes()[0] ^ 1]) + path.read_bytes()[1:])
    self.assertEqual(self.store.check_files(pace=1e12)["bad"], 1)
    self.assertEqual(sorted(self.store.index()["drives"][A]), ["0/qlog.zst"])
    self.put(A, "0/rlog.zst", MB, 1000)
    self.assertEqual(self.store.check_files(pace=1e12)["bad"], 0)

  def test_a_backup_is_due_again_when_something_changed(self):
    self.assertTrue(self.store.backup_due())
    store.write_json(self.store.root / "formats.json", {"formats": []})
    made = self.store.back_up()
    os.utime(made, (self.time, self.time))  # the test's own clock
    ago = self.time - 60
    for path in self.store.root.rglob("*.json"):
      os.utime(path, (ago, ago))
    self.assertFalse(self.store.backup_due())
    store.write_json(self.store.root / "formats.json", {"formats": [{"name": "mine"}]})
    os.utime(self.store.root / "formats.json", (ago + 120, ago + 120))
    self.assertTrue(self.store.backup_due())
    self.assertEqual(self.store.back_up(), made)  # that of the day is replaced
    with tarfile.open(made) as tar:
      self.assertIn(b"mine", tar.extractfile("formats.json").read())

  def test_backups_have_no_secrets(self):
    self.put(A, "0/qlog.zst", 10, 1000)
    for name in ("tokens.json", "sessions.json", "account.json"):
      (self.store.root / name).write_text("{}")
    for _ in range(store.BACKUPS_KEPT + 2):
      self.time += 86400
      self.store.back_up()
    self.assertEqual(len(self.store.backups()), store.BACKUPS_KEPT)
    with tarfile.open(self.store.backups()[0]) as tar:
      names = tar.getnames()
    self.assertIn("account.json", names)
    self.assertIn(f"drives/{A}/meta.json", names)
    self.assertFalse({"tokens.json", "sessions.json"} & set(names))

  def test_a_backup_put_back_into_an_empty_folder(self):
    self.put(A, "record.json", b'{"seconds": 5}', 1000)
    self.put(A, "0/qcamera.ts", MB, 1000)
    self.put(A, "0/fcamera.hevc", MB, 1000)
    self.store.change(A, title="Home to work", note="Rain")
    self.put(B, "0/qlog.zst", 10, 2000)
    self.store.remove(B, "deleted")
    self.store.add_settings(b'{"settings": {"a": 1}}')
    for name, value in (("account.json", {"name": "x"}), ("formats.json", {"formats": []}), ("tokens.json", {"viewer": "secret"}),
                        ("shares.json", {"shares": {"1": {"source": "cloud"}, "2": {"source": "archive"}}})):
      store.write_json(self.store.root / name, value)
    backup = self.store.back_up().read_bytes()
    new = store.Store(self.folder / "new", 20 * MB, 0, free_space=lambda: self.free)
    told = new.restore_state(io.BytesIO(backup))
    self.assertEqual(told, {"drives": 1, "links": 2, "account": True, "kept": []})
    meta = new.meta(A)
    self.assertEqual((meta["title"], meta["note"], meta["time"], list(meta["files"])), ("Home to work", "Rain", 1000, ["record.json"]))
    self.assertEqual(new.index()["gone"], {B: "deleted"})
    self.assertEqual(list(new.index()["drives"][A]), ["record.json"])  # so the 3X sends the rest again
    self.assertEqual(new.get_settings(new.settings_versions()[0])["settings"], {"a": 1})
    self.assertEqual({i: s.get("lost") for i, s in store.read_json(new.root / "shares.json", {})["shares"].items()}, {"1": True, "2": None})
    self.assertFalse((new.root / "tokens.json").exists())
    self.assertEqual([e["kind"] for e in new.events()], [e["kind"] for e in self.store.events()])
    # once more: nothing that is there now is touched, unless that is what was asked for
    store.write_json(new.root / "account.json", {"name": "newer"})
    new.change(A, title="Newer")
    told = new.restore_state(io.BytesIO(backup))
    self.assertEqual((told["drives"], told["account"], "account.json" in told["kept"]), (0, False, True))
    self.assertEqual((new.meta(A)["title"], store.read_json(new.root / "account.json", {})), ("Newer", {"name": "newer"}))
    self.assertTrue(new.restore_state(io.BytesIO(backup), over=True)["account"])
    self.assertEqual(store.read_json(new.root / "account.json", {}), {"name": "x"})

  def test_what_isnt_a_backup_changes_nothing(self):
    for files in ({"../evil.json": b"{}", "account.json": b"{}"}, {"drives/../../x/meta.json": b"{}", "account.json": b"{}"},
                  {"account.json": b"{cut"}, {"x": b"1"}):
      data = io.BytesIO()
      with tarfile.open(fileobj=data, mode="w:gz") as tar:
        for name, content in files.items():
          info = tarfile.TarInfo(name)
          info.size = len(content)
          tar.addfile(info, io.BytesIO(content))
      new = store.Store(self.folder / "new" / "cloud", 20 * MB, 0, free_space=lambda: self.free)
      try:
        new.restore_state(io.BytesIO(data.getvalue()))
      except store.Refused:
        self.assertFalse((new.root / "account.json").exists())
      self.assertEqual([p.name for p in self.folder.rglob("*") if "evil" in p.name or p.name == "x"], [])
      shutil.rmtree(new.root)

  def test_what_happened_is_noted(self):
    self.put(A, "0/qlog.zst", 10, 1000)
    self.store.set_keep(A, True)
    with (self.store.root / "events.jsonl").open("a") as f:
      f.write('{"cut o')
    self.store.remove(A, "deleted")
    self.assertEqual([e["kind"] for e in self.store.events()], ["deleted", "kept", "arrived"])


class OnThePc(Cloud):
  def setUp(self):
    super().setUp()
    self.server = server.Server("127.0.0.1", 0, self.store, {"device": "d" * 43, "viewer": "v" * 43, "archive": "a" * 43})
    self.server.quiet = True
    threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    self.addCleanup(self.server.server_close)
    self.addCleanup(self.server.shutdown)
    self.pc = self.folder / "pc"
    self.room = 10**12
    self.why = ""
    patch = mock.patch.object(keep_sync, "BACKUPS", self.folder / "backups")
    patch.start()
    self.addCleanup(patch.stop)
    self.saver = keep_sync.Saver(keep_sync.Cloud(f"http://127.0.0.1:{self.server.server_address[1]}", "a" * 43), self.pc, lambda text: None, lambda: self.why,
                                 pace=1e12,
                                 free=lambda path: self.room)
    self.put(A, "record.json", b"{}", 1_700_000_000)
    self.video = made.qcamera(frames=100)
    self.put(A, "0/qcamera.ts", self.video, 1_700_000_000)
    self.put(A, "0/fcamera.hevc", MB, 1_700_000_000)
    self.put(B, "0/qcamera.ts", self.video, 1_700_000_000)

  def place(self) -> Path:
    return next(self.pc.glob(f"*({A})"))

  def test_only_kept_drives_and_the_server_knows(self):
    self.assertEqual(self.saver.run(), "")
    self.assertEqual(list(self.pc.glob("*")), [])
    self.store.set_keep(A, True)
    self.assertEqual(self.saver.run(), "")
    self.assertEqual(len(list(self.pc.glob("*"))), 1)
    self.assertEqual((self.place() / "originals" / "0" / "qcamera.ts").read_bytes(), self.video)
    self.assertEqual((self.place() / "originals" / "0" / "fcamera.hevc").stat().st_size, MB)
    self.assertEqual((self.place() / "drive.mp4").read_bytes()[4:8], b"ftyp")
    self.assertTrue(self.store.safe(self.store.meta(A)))
    self.assertEqual(self.store.events()[0]["kind"], "saved")
    self.assertGreater(self.store.pc()["used"], MB)
    changed = {p: p.stat().st_mtime_ns for p in self.pc.rglob("*") if p.is_file()}
    self.saver.run()
    self.assertEqual(changed, {p: p.stat().st_mtime_ns for p in self.pc.rglob("*") if p.is_file()})  # nothing twice

  def test_nothing_here_goes_when_the_cloud_deletes(self):
    self.store.set_keep(A, True)
    self.saver.run()
    self.store.remove(A, "deleted")
    self.saver.run()
    self.assertTrue((self.place() / "drive.mp4").is_file())
    self.assertTrue((self.place() / "originals" / "0" / "fcamera.hevc").is_file())

  def test_a_file_that_was_deleted_here_is_not_called_safe(self):
    self.store.set_keep(A, True)
    self.saver.run()
    (self.place() / "originals" / "0" / "fcamera.hevc").unlink()
    self.room = 0
    self.assertIn("less than 25 GB", self.saver.run())
    self.assertFalse(self.store.safe(self.store.meta(A)))
    self.assertIn("less than 25 GB", self.store.pc()["problem"])
    self.room = 10**12
    self.saver.run()
    self.assertTrue(self.store.safe(self.store.meta(A)))

  def test_a_changed_file_is_noticed_and_replaced(self):
    self.store.set_keep(A, True)
    self.saver.run()
    path = self.place() / "originals" / "0" / "fcamera.hevc"
    right = path.read_bytes()
    path.write_bytes(bytes([right[0] ^ 1]) + right[1:])  # as long as before, and never by chance the same
    os.utime(path, ns=(1, 1))
    self.why = "a game"
    self.assertEqual(self.saver.run(), "a game")
    self.assertFalse(self.store.safe(self.store.meta(A)))  # known at once, also while nothing may be fetched
    self.why = ""
    self.saver.run()
    self.assertEqual(path.read_bytes(), right)
    self.assertTrue(self.store.safe(self.store.meta(A)))
    os.utime(path, ns=(1, 1))  # touched, but the same
    self.saver.run()
    self.assertTrue(self.store.safe(self.store.meta(A)))

  def test_a_lost_folder_is_not_called_safe(self):
    self.store.set_keep(A, True)
    self.saver.run()
    shutil.rmtree(self.pc)
    for self.why, self.room in (("a game", 10**12), ("", 0)):
      self.saver.run()
      self.assertFalse(self.store.meta(A).get("archived"))
      self.assertFalse(self.store.safe(self.store.meta(A)))

  def test_it_goes_on_where_it_stopped_and_checks_the_hash(self):
    self.store.set_keep(A, True)
    data = (self.store.drives / A / "files" / "0" / "fcamera.hevc").read_bytes()
    part = self.saver.place({"drive": A, "time": 1_700_000_000}) / "originals" / "0" / "fcamera.hevc.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(data[:1000])
    self.saver.run()
    self.assertEqual(part.with_suffix("").read_bytes(), data)
    part.with_suffix("").unlink()
    part.write_bytes(b"wrong" + data[5:1000])
    self.saver.run()
    self.assertFalse(part.exists())
    self.assertFalse(self.store.safe(self.store.meta(A)))
    self.saver.run()
    self.assertTrue(self.store.safe(self.store.meta(A)))

  def test_it_leaves_a_game_alone(self):
    self.store.set_keep(A, True)
    self.why = "paused while larp.exe runs"
    self.assertEqual(self.saver.run(), self.why)
    self.assertEqual(list(self.pc.glob("*")), [])
    self.assertEqual(self.store.pc()["paused"], self.why)

  def test_names_from_the_server_stay_in_the_folder(self):
    index = {"drives": [{"drive": A, "files": {"../../evil": [1, "0" * 64, False], "0/../../x.ts": [1, "0" * 64, False]}},
                        {"drive": "../evil--x", "files": {}}]}
    with mock.patch.object(self.saver.cloud, "ask", lambda path, body=None: index):
      self.saver.run()
    self.assertEqual([p for p in self.folder.rglob("*") if "evil" in p.name or p.name.startswith("x.ts")], [])

  def test_the_backups_come_along_also_during_a_game(self):
    saved = self.store.back_up()
    self.why = "paused while larp.exe runs"
    self.assertEqual(self.saver.run(), self.why)
    self.assertEqual([p.read_bytes() for p in (self.folder / "backups").glob("state-*.tar.gz")], [saved.read_bytes()])

  def test_small_files_go_on_when_the_disk_is_nearly_full(self):
    self.store.set_keep(A, True)
    self.store.set_keep(B, True)
    self.room = 20 * 10**9
    self.assertIn("less than 25 GB", self.saver.run())
    for drive in (A, B):
      place = next(self.pc.glob(f"*({drive})"))
      self.assertTrue((place / "originals" / "0" / "qcamera.ts").is_file())
      self.assertTrue((place / "drive.mp4").is_file())
    self.assertFalse((self.place() / "originals" / "0" / "fcamera.hevc").exists())

  def test_another_disk_when_the_first_is_full(self):
    first, second = self.pc, self.folder / "second"
    rooms = {first: 10**10, second: 10**12}
    self.saver.folders = [first, second]
    self.saver.free = lambda path: next(size for f, size in rooms.items() if f == path or f in path.parents)
    self.store.set_keep(A, True)
    self.assertEqual(self.saver.run(), "")
    self.assertTrue(self.store.safe(self.store.meta(A)))
    self.assertEqual((len(list(first.glob("*"))), len(list(second.glob("*")))), (0, 1))
    rooms[first] = 10**13
    self.saver.run()  # it stays where it is
    self.assertEqual((len(list(first.glob("*"))), len(list(second.glob("*")))), (0, 1))

  def test_its_token_opens_nothing_else(self):
    with self.assertRaises(urllib.error.HTTPError) as refused:
      self.saver.cloud.ask("/api/drives")
    self.assertEqual(refused.exception.code, 403)


if __name__ == "__main__":
  unittest.main()
