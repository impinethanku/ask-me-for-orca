"""The macOS popup window, shown off-screen. Runs on a Mac only: python3 -m unittest test_popup_mac"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

import ask_config
import ask_popup

WINDOW = Path(__file__).with_name("ask_popup_mac.js")
PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
QS = [{"question": "Where?", "options": [{"label": "A"}, {"label": "B"}]}]
TYPE = 'var m=document.querySelector(".memo");m.value="%s";m.dispatchEvent(new Event("input",{bubbles:true}))'
# The popup's windows as the screen has them: the list of windows needs no permission for these keys.
WINDOWS = """ObjC.import("CoreGraphics")
function run(argv) {
  var all = ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(0, 0))) || []
  return JSON.stringify(all.filter(function (w) { return w.kCGWindowOwnerPID === +argv[0] && w.kCGWindowLayer === 3 }).map(function (w) { return w.kCGWindowAlpha }))
}"""
# The same list read again and again for argv[1] seconds in one osascript, so that each look costs no new process.
SAMPLES = """ObjC.import("CoreGraphics")
function run(argv) {
  var seen = [], until = Date.now() + 1000 * +argv[1]
  while (Date.now() < until) {
    var all = ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(0, 0))) || []
    var now = all.filter(function (w) { return w.kCGWindowOwnerPID === +argv[0] && w.kCGWindowLayer === 3 }).map(function (w) { return w.kCGWindowAlpha })
    if (now.length) seen.push(now)
    delay(0.1)
  }
  return JSON.stringify(seen)
}"""


@unittest.skipUnless(sys.platform == "darwin", "macOS window")
@unittest.skipIf(os.environ.get("ASK_POPUP_HEADLESS") == "1", "macOS window, headless run")
class MacPopupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()

    def start(self, name="one", test=None, questions=QS, wait=15, **more):
        d = self.dir
        spec = ask_popup.popup_spec({**ask_config.default_values(), "LANGUAGE": "en"},
                                    {"mode": "questions", "questions": questions}, "my-app", "#fff", away=False)
        spec.update(dict(wait_sec=wait, attach_dir=str(d / "images"), draft_dir=str(d / "images"), fold=str(d / f"{name}.min"),
                         unfold=str(d / f"{name}.open"), typing=str(d / f"{name}.typing"), restore=str(d / f"{name}.restore"),
                         board_draft=str(d / f"{name}.board"), _test={"place": str(d / f"{name}.place"), "workh": 900, **(test or {})}), **more)
        spec["page"] = more.get("page") or ask_popup.ui_page(spec)
        sp, out = d / f"{name}.spec", d / f"{name}.out"
        sp.write_text(json.dumps(spec), encoding="utf-8")
        process = subprocess.Popen(["/usr/bin/osascript", "-l", "JavaScript", str(WINDOW), str(sp), str(out)], stderr=subprocess.PIPE)
        self.addCleanup(lambda: (process.poll() is None and process.kill(), process.wait(), process.stderr.close()))
        return process, out

    def result(self, started, code=0):
        process, out = started
        process.wait(timeout=40)
        self.assertEqual(process.returncode, code, process.stderr.read())
        return json.loads(out.read_text(encoding="utf-8")) if out.exists() else None

    def until(self, check, seconds=12):
        end = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), end, "nothing happened")
            time.sleep(.05)

    def place(self, name):
        path = self.dir / f"{name}.place"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def alphas(self, started):
        found = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", WINDOWS, str(started[0].pid)],
                               capture_output=True, text=True, timeout=20)
        self.assertEqual(found.returncode, 0, found.stderr)
        return json.loads(found.stdout)

    def samples(self, started, seconds):
        found = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", SAMPLES, str(started[0].pid), str(seconds)],
                               capture_output=True, text=True, timeout=seconds + 20)
        self.assertEqual(found.returncode, 0, found.stderr)
        return json.loads(found.stdout)

    def test_no_window_shows_before_it_has_its_place(self):
        # macOS pulls both onto the screen: a window still waiting for the page, and a test window put off every screen.
        # "waiting" first: it ends by itself about 8 seconds after it starts.
        runs = {"waiting": self.start("waiting", {"onscreen": True}, page="<head></head><body></body>"), "test": self.start("test", wait=12)}
        for name, started in runs.items():
            with self.subTest(name):
                self.until(lambda: self.alphas(started))
                if name == "test":
                    self.until(lambda: self.place("test"))
                seen = self.samples(started, 3 if name == "waiting" else 1)
                self.assertTrue(seen, "the window was gone")
                self.assertEqual({tuple(s) for s in seen}, {(0,)}, seen)
        self.assertIsNone(self.result(runs["waiting"], code=3))
        self.result(runs["test"])

    def test_a_window_shows_once_it_has_its_place(self):
        # On the screen for a moment, at the edge of it; it never takes the keyboard by itself.
        started = self.start("shown", {"onscreen": True})
        self.until(lambda: self.place("shown"))
        self.until(lambda: self.alphas(started) == [1])
        (self.dir / "shown.board").touch()
        self.result(started)

    def test_a_fold_file_that_cannot_be_written_still_folds(self):
        # No room for "b", so it starts as an icon; its fold file can't be written. The page must still hear that it folded.
        wrote = 'var i=setInterval(function(){if(document.body.classList.contains("folded")){clearInterval(i);post({type:"draft",has:true,text:""})}},50)'
        runs = [self.start("a", {"workh": 200}, wait=8)]
        self.until(lambda: self.place("a"))
        runs.append(self.start("b", {"workh": 200, "eval": wrote}, wait=8, fold=str(self.dir / "none" / "b.min")))
        self.until(lambda: (self.place("b") or {}).get("Folded"))
        self.until((self.dir / "b.typing").exists)
        self.assertFalse((self.dir / "none").exists())
        for started in runs:
            self.result(started)

    def test_sends_the_choice_the_note_and_the_image(self):
        got = self.result(self.start(test={"pick": True, "send": True, "img": PNG, "eval": TYPE % "soon"}))
        self.assertTrue(got["answers"]["Where?"].startswith("A (note: soon) ([Attached images] "), got)
        self.assertEqual(got["picked"], {"Where?": ["A"]})
        self.assertEqual(len(list((self.dir / "images").glob("*.png"))), 1)
        self.assertIsNone(self.place("one"), "its place is free again")

    def test_a_large_image_arrives_whole(self):
        import base64
        data = os.urandom(6_000_000)
        self.result(self.start(test={"send": True, "img": "data:image/png;base64," + base64.b64encode(data).decode()}))
        self.assertEqual(next((self.dir / "images").glob("*.png")).read_bytes(), data)

    def test_time_out_board_answer_and_a_gone_hook_keep_the_draft(self):
        def board():
            started = self.start("board", {"eval": TYPE % "half"})
            self.until((self.dir / "board.typing").exists)
            (self.dir / "board.board").touch()
            return started

        gone = subprocess.Popen(["/bin/sleep", "3"])
        runs = {"time": self.start("time", {"eval": TYPE % "half"}, wait=3), "gone": self.start("gone", {"eval": TYPE % "half"}, owner_pid=gone.pid), "board": board()}
        gone.wait()
        for name, started in runs.items():
            with self.subTest(name):
                self.assertIn("half", Path(self.result(started)["draft"]).read_text(encoding="utf-8"))

    def test_popups_stack_and_a_full_stack_folds(self):
        runs = [self.start("a", wait=7)]
        self.until(lambda: self.place("a"))
        runs.append(self.start("b", wait=7))
        self.until(lambda: self.place("b"))
        runs.append(self.start("c", wait=7, questions=QS * 6))
        self.until(lambda: self.place("c"))
        a, b, c = map(self.place, "abc")
        self.assertEqual(a["Bottom"], 900)
        self.assertEqual(b["Bottom"], a["Top"] - 8)
        self.assertTrue(c["Folded"], c)
        self.assertEqual(c["Bottom"], b["Top"] - 8)
        for started in runs:
            self.result(started)

    def test_fold_and_unfold(self):
        started = self.start(test={"fold": True, "eval": TYPE % "kept"}, wait=6)
        self.until((self.dir / "one.min").exists)
        (self.dir / "one.open").touch()
        self.until(lambda: not (self.dir / "one.min").exists() and not self.place("one")["Folded"])
        self.assertIn("kept", Path(self.result(started)["draft"]).read_text(encoding="utf-8"))

    def test_a_page_that_never_draws_ends_with_3(self):
        self.assertIsNone(self.result(self.start(page="<head></head><body></body>"), code=3))


if __name__ == "__main__":
    unittest.main()
