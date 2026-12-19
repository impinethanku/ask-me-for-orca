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
        spec.update(wait_sec=wait, attach_dir=str(d / "images"), draft_dir=str(d / "images"), fold=str(d / f"{name}.min"),
                    unfold=str(d / f"{name}.open"), typing=str(d / f"{name}.typing"), restore=str(d / f"{name}.restore"),
                    board_draft=str(d / f"{name}.board"), _test={"place": str(d / f"{name}.place"), "workh": 900, **(test or {})}, **more)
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
