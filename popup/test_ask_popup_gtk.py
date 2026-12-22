"""Real X11 input tests for the GTK Ask Me window. Run only under Xvfb."""

import binascii
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import zlib
import struct

if not sys.platform.startswith("linux"):
    raise unittest.SkipTest("The GTK popup is the Linux window")

import ask_config
import ask_popup
import ask_popup_gtk


HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent.parent / "linux-job" / "window" / "결과"
def png_image():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", binascii.crc32(kind + data) & 0xffffffff)
    rows = (b"\x00" + b"\xff\xc0\x30" * 12) * 12
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", 12, 12, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


PNG = png_image()


def run(*args, timeout=8, check=True, env=None):
    return subprocess.run(args, timeout=timeout, env=env, check=check,
                          text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def await_file(path, timeout=8):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if Path(path).exists():
            return True
        time.sleep(.06)
    return False


def await_width(get_width, expected, timeout=8):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        try:
            if get_width() == expected:
                return True
        except (OSError, subprocess.CalledProcessError):
            pass
        time.sleep(.08)
    return False


def workarea_height():
    """The work area height openbox publishes, read without GDK so the test doesn't reuse the popup's own code."""
    found = re.search(r"=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)", run("xprop", "-root", "_NET_WORKAREA", timeout=5).stdout)
    return int(found.group(4)) if found else None


class GTKHelpers:
    RC = None  # an openbox rc.xml for this class, or None for openbox's defaults

    @classmethod
    def setUpClass(cls):
        if (not os.environ.get("DISPLAY") or os.environ.get("GDK_BACKEND") != "x11"
                or os.environ.get("LIBGL_ALWAYS_SOFTWARE") != "1"):
            # These windows must never open on a real screen. CI sets ASK_ME_REQUIRE_GTK=1 so a skip fails there.
            why = "Run only with GDK_BACKEND=x11 and LIBGL_ALWAYS_SOFTWARE=1 under xvfb-run"
            if os.environ.get("ASK_ME_REQUIRE_GTK") == "1":
                raise RuntimeError(why)
            raise unittest.SkipTest(why)
        check = run("xdpyinfo", timeout=5).stdout
        if "X.Org" not in check and "Xvfb" not in check:
            raise RuntimeError("This test requires an Xvfb display")
        if "window id #" in run("xprop", "-root", "_NET_SUPPORTING_WM_CHECK", check=False, timeout=5).stdout:
            raise RuntimeError("Another window manager is already running on this display")
        command = ["openbox", "--sm-disable"]
        if cls.RC:
            cls.rc = tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False)
            cls.addClassCleanup(os.unlink, cls.rc.name)  # Also when setup fails below.
            cls.rc.write(cls.RC)
            cls.rc.close()
            command += ["--config-file", cls.rc.name]
        cls.wm_log = tempfile.TemporaryFile()  # A file, not a pipe: a full pipe would stall openbox.
        cls.addClassCleanup(cls.wm_log.close)
        cls.wm = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=cls.wm_log)
        cls.addClassCleanup(cls.stop_wm)  # Also when setup fails below; tearDownClass isn't run then.
        # openbox quits soon after starting when another window manager holds this display,
        # even one without the EWMH check above.
        until = time.monotonic() + 1.5
        while time.monotonic() < until and cls.wm.poll() is None:
            time.sleep(.1)
        if cls.wm.poll() is not None:
            cls.wm_log.seek(0)
            err = cls.wm_log.read().decode(errors="replace").strip()
            raise RuntimeError("openbox exited with code %s: %s" % (cls.wm.returncode, err or "no message"))
        RESULTS.mkdir(parents=True, exist_ok=True)

    @classmethod
    def stop_wm(cls):
        cls.wm.terminate()
        try:
            cls.wm.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.wm.kill()
            cls.wm.wait(timeout=5)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ask_gtk_test_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.processes = []
        self.addCleanup(self.end_processes)
        self.counter = 0

    def end_processes(self):
        for proc in self.processes:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.communicate(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate(timeout=6)

    def popup(self, mode="text", **extra):
        self.counter += 1
        title = "Ask GTK test " + str(os.getpid()) + "_" + str(time.time_ns())
        raw = {"mode": mode, "title": title, "who": "에이전트", "language": "ko",
               "labels": ask_config.LABELS["ko"], "color": "#ffd23f",
               "text": "한글 질문에 답해 주세요.", "wait_sec": 20, "away_sec": 0,
               "attach_dir": str(self.root), "draft_dir": str(self.root),
               "typing": str(self.root / "typing"), "restore": str(self.root / "restore.json"),
               "board_draft": str(self.root / "board_draft"),
               "place": str(self.root / ("popup" + str(self.counter) + ".place"))}
        raw.update(extra)
        ready_file = self.root / ("ready" + str(self.counter))
        self.draft_file = self.root / ("draft" + str(self.counter) + ".txt")
        raw["_test"] = {**(raw.get("_test") or {}), "ready_file": str(ready_file), "wait": 80,
                        "draft_file": str(self.draft_file)}
        spec = ask_popup.ui_spec(raw)
        spec_path = self.root / ("spec" + str(self.counter) + ".json")
        output = self.root / ("out" + str(self.counter) + ".json")
        spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        env = os.environ.copy()
        if hasattr(self, "opener"):
            env["ASK_POPUP_OPEN_COMMAND"] = str(self.opener)
            env["ASK_POPUP_OPEN_LOG"] = str(self.root / "opened.txt")
        proc = subprocess.Popen([sys.executable, str(HERE / "ask_popup_gtk.py"),
                                 str(spec_path), str(output)], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.processes.append(proc)
        window = self.find_window(title, proc)
        self.assertTrue(await_file(ready_file, 12), "WebKit page not ready")
        self.await_settled(window)
        return proc, window, output

    def await_settled(self, window, timeout=4):
        # The page can still resize the window after "ready" (late fonts on a cold start),
        # so clicks measured from the first size could miss the answer box.
        last, still_since = None, time.monotonic()
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            now = self.geometry(window)
            if now != last:
                last, still_since = now, time.monotonic()
            elif time.monotonic() - still_since >= .5:
                return
            time.sleep(.1)
        self.fail("Popup window kept changing size or place: last %r" % (last,))

    def find_window(self, title, proc):
        until = time.monotonic() + 12
        while time.monotonic() < until:
            found = run("xdotool", "search", "--onlyvisible", "--name", title,
                        check=False, timeout=2)
            if found.returncode == 0 and found.stdout.strip():
                return found.stdout.splitlines()[-1]
            if proc.poll() is not None:
                stdout, stderr = proc.communicate(timeout=2)
                self.fail("Popup exited early: %s %r %r" % (proc.returncode, stdout, stderr))
            time.sleep(.1)
        self.fail("Popup window did not appear: " + title)

    def geometry(self, window):
        text = run("xdotool", "getwindowgeometry", "--shell", window).stdout
        props = dict(line.strip().split("=", 1) for line in text.splitlines() if "=" in line)
        return tuple(int(props[key]) for key in ("X", "Y", "WIDTH", "HEIGHT"))

    def click(self, window, x, y):
        left, top, width, height = self.geometry(window)
        self.assertLess(x, width)
        self.assertLess(y, height)
        run("xdotool", "mousemove", str(left + x), str(top + y))
        run("xdotool", "click", "1")
        time.sleep(.2)

    def type(self, value):
        # Right after a click the answer box may not have the keyboard yet (seen on a cold CI runner:
        # the first letters were lost). Probe with one letter, read the draft text the page reports,
        # erase every probe letter that arrived (late ones included), then type and check the value.
        def text():
            try:
                return self.draft_file.read_text(encoding="utf-8")
            except OSError:
                return ""

        def wait_for(check, timeout):
            until = time.monotonic() + timeout
            while time.monotonic() < until:
                if check():
                    return True
                time.sleep(.06)
            return check()

        # Every caller types into an empty answer box, so the result must be exactly the value.
        self.assertEqual(text(), "", "type() expects an empty answer box")
        for _ in range(10):
            run("xdotool", "type", "--clearmodifiers", "--", "x")
            if wait_for(lambda: text() != "", 1):
                break
        else:
            self.fail("The answer box never took keyboard input")
        settled_since = None
        until = time.monotonic() + 5
        while time.monotonic() < until:
            if text():
                for _ in range(len(text())):
                    run("xdotool", "key", "--clearmodifiers", "BackSpace")
                settled_since = None
            elif settled_since is None:
                settled_since = time.monotonic()
            elif time.monotonic() - settled_since >= .6:
                break
            time.sleep(.15)
        self.assertEqual(text(), "", "The focus check letters were not all erased")
        run("xdotool", "type", "--clearmodifiers", "--delay", "20", "--", value)
        # A late probe letter or a lost one makes this fail instead of passing with the wrong answer.
        self.assertTrue(wait_for(lambda: text() == value, 4), "Typed text is not exactly %r: %r" % (value, text()))
        held_until = time.monotonic() + .6
        while time.monotonic() < held_until:
            self.assertEqual(text(), value, "The answer changed after typing")
            time.sleep(.06)

    def key(self, name):
        run("xdotool", "key", "--clearmodifiers", name)

    def screenshot(self, window, name, min_bytes=2000):
        path = RESULTS / name
        for attempt in range(6):
            time.sleep(.6)
            x, y, width, height = self.geometry(window)
            run("scrot", "-o", "-a", "%d,%d,%d,%d" % (x, y, width, height), str(path))
            if path.stat().st_size > min_bytes:
                break
        self.assertGreater(path.stat().st_size, min_bytes)

    def result(self, proc, output, timeout=12):
        stdout, stderr = proc.communicate(timeout=timeout)
        self.assertEqual(proc.returncode, 0, stderr.decode("utf-8", "replace")[-1000:])
        self.assertTrue(output.is_file(), stderr.decode("utf-8", "replace")[-1000:])
        return json.loads(output.read_text(encoding="utf-8"))


class GTKPopupTests(GTKHelpers, unittest.TestCase):
    def test_single_choice_mouse_send_and_capture(self):
        question = {"question": "어떤 옵션을 선택할까요?", "header": "선택",
                    "multiSelect": False, "options": [{"label": "첫 번째", "description": "간단한 설명"},
                                                       {"label": "두 번째", "description": "다른 설명"}]}
        proc, window, output = self.popup(mode="questions", questions=[question])
        time.sleep(1.0)
        self.screenshot(window, "선택지 질문.png")
        self.click(window, 39, 157)
        self.key("ctrl+Return")
        response = self.result(proc, output)
        self.assertEqual(response.get("picked"), {question["question"]: ["첫 번째"]}, response)
        self.assertEqual(response["answers"][question["question"]], "첫 번째")

    def test_multi_choice_mouse_send(self):
        question = {"question": "복수 선택", "multiSelect": True,
                    "options": [{"label": "A"}, {"label": "B"}]}
        proc, window, output = self.popup(mode="questions", questions=[question])
        time.sleep(.5)
        self.click(window, 39, 134)
        self.click(window, 39, 183)
        self.key("ctrl+Return")
        response = self.result(proc, output)
        self.assertEqual(response["picked"][question["question"]], ["A", "B"], response)

    def test_text_keyboard_send_and_capture(self):
        proc, window, output = self.popup()
        time.sleep(.8)
        self.screenshot(window, "글 질문.png")
        _, _, _, height = self.geometry(window)
        self.click(window, 125, height - 146)
        self.type("typing via xdotool")
        self.assertTrue(await_file(self.root / "typing"), "Typing marker not created")
        self.key("ctrl+Return")
        response = self.result(proc, output)
        self.assertEqual(response, {"answer": "typing via xdotool"})

    def test_shown_popup_tells_the_panel_there_is_a_screen(self):
        state = self.root / "screen_state"
        state.write_text("xwayland", encoding="utf-8")  # An earlier window failed; this one opens.
        proc, window, output = self.popup(screen_state=str(state))
        until = time.monotonic() + 5
        while time.monotonic() < until and state.read_text(encoding="utf-8") != "ok":
            time.sleep(.1)
        self.assertEqual(state.read_text(encoding="utf-8"), "ok")
        self.click(window, 573, 26)
        self.assertEqual(self.result(proc, output), {"closed": True})

    def test_skip_and_close(self):
        for mode in ("skip", "close"):
            with self.subTest(mode=mode):
                proc, window, output = self.popup()
                time.sleep(.4)
                _, _, _, height = self.geometry(window)
                if mode == "skip":
                    self.click(window, 364, height - 38)
                else:
                    self.click(window, 573, 26)
                value = self.result(proc, output)
                self.assertEqual(value, {"skip": True} if mode == "skip" else {"closed": True})

    def test_skip_focus_app_raises_target(self):
        target = subprocess.Popen(["xmessage", "-name", "askgtktarget",
                                   "-title", "Ask GTK target", "-buttons", "OK", "Target"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        other = subprocess.Popen(["xmessage", "-name", "askgtkother",
                                  "-title", "Ask GTK decoy", "-buttons", "OK", "Other"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.processes.extend([target, other])
        target_window = self.find_window("Ask GTK target", target)
        other_window = self.find_window("Ask GTK decoy", other)
        run("xdotool", "windowactivate", "--sync", other_window)
        self.assertEqual(int(run("xdotool", "getactivewindow").stdout), int(other_window))

        proc, window, output = self.popup(focus_app="askgtktarget")
        self.assertEqual(int(run("xdotool", "getactivewindow").stdout), int(other_window),
                         "The popup must not steal focus before the click")
        _, _, _, height = self.geometry(window)
        self.click(window, 364, height - 38)
        self.assertEqual(self.result(proc, output), {"skip": True})
        deadline = time.monotonic() + 3
        active = 0
        while time.monotonic() < deadline:
            active = int(run("xdotool", "getactivewindow").stdout)
            if active == int(target_window):
                break
            time.sleep(.1)
        self.assertEqual(active, int(target_window), "Skip did not activate focus_app")

        run("xdotool", "windowminimize", target_window)
        run("xdotool", "windowactivate", "--sync", other_window)
        proc, window, output = self.popup(focus_app="askgtktarget")
        _, _, _, height = self.geometry(window)
        self.click(window, 364, height - 38)
        self.assertEqual(self.result(proc, output), {"skip": True})
        deadline = time.monotonic() + 3
        active = 0
        while time.monotonic() < deadline:
            active = int(run("xdotool", "getactivewindow").stdout)
            if active == int(target_window):
                break
            time.sleep(.1)
        self.assertEqual(active, int(target_window), "Skip did not restore minimized focus_app")

    def test_skip_raises_nonfocusable_clock(self):
        clock = subprocess.Popen(["xclock", "-geometry", "160x160+100+100"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        other = subprocess.Popen(["xmessage", "-title", "Ask GTK other window",
                                  "-buttons", "OK", "Other"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.processes.extend([clock, other])
        clock_window = self.find_window("xclock", clock)
        other_window = self.find_window("Ask GTK other window", other)
        run("xdotool", "windowactivate", "--sync", other_window)
        hints = run("xprop", "-id", clock_window, "WM_HINTS").stdout
        self.assertIn("Client accepts input or input focus: False", hints)

        proc, window, output = self.popup(focus_app="xclock")
        _, _, _, height = self.geometry(window)
        self.click(window, 364, height - 38)
        self.assertEqual(self.result(proc, output), {"skip": True})
        stacking = run("xprop", "-root", "_NET_CLIENT_LIST_STACKING").stdout
        windows = [int(w, 16) for w in re.findall(r"0x[0-9a-fA-F]+", stacking)]
        self.assertIn(int(clock_window), windows, stacking)
        self.assertIn(int(other_window), windows, stacking)
        self.assertGreater(windows.index(int(clock_window)), windows.index(int(other_window)),
                           "The non-focusable clock was not raised above the other app")

    def test_timeout_saves_edited_draft(self):
        proc, window, output = self.popup(wait_sec=4)
        _, _, _, height = self.geometry(window)
        self.click(window, 110, height - 146)
        self.type("unsent work")
        value = self.result(proc, output, timeout=10)
        self.assertTrue(value["timeout"], value)
        self.assertIn("unsent work", Path(value["draft"]).read_text(encoding="utf-8-sig"))

    def test_idle_closes_without_draft(self):
        proc, window, output = self.popup(away_sec=1, wait_sec=15)
        self.assertEqual(self.result(proc, output, timeout=8), {"away": True})

    def test_idle_keeps_active_draft(self):
        proc, window, output = self.popup(away_sec=1, wait_sec=15)
        _, _, _, height = self.geometry(window)
        self.click(window, 110, height - 146)
        self.type("still writing")
        self.assertTrue(await_file(self.root / "typing"))
        time.sleep(4.5)
        self.assertIsNone(proc.poll(), "Idle check closed a popup with an active draft")
        self.key("ctrl+Return")
        self.assertEqual(self.result(proc, output), {"answer": "still writing"})

    def test_idle_zero_disables_auto_close(self):
        proc, window, output = self.popup(away_sec=0, wait_sec=15)
        time.sleep(4.5)
        self.assertIsNone(proc.poll(), "away_sec=0 should disable idle close")
        self.click(window, 573, 26)
        self.assertEqual(self.result(proc, output), {"closed": True})

    def test_owner_exit_keeps_draft(self):
        owner = subprocess.Popen(["sleep", "60"])
        self.processes.append(owner)
        proc, window, output = self.popup(owner_pid=owner.pid)
        _, _, _, height = self.geometry(window)
        self.click(window, 110, height - 146)
        self.type("owner's draft")
        self.assertTrue(await_file(self.root / "typing"))
        owner.terminate()
        owner.wait(timeout=3)
        value = self.result(proc, output, timeout=8)
        self.assertIn("owner's draft", Path(value["draft"]).read_text(encoding="utf-8-sig"))

    def test_board_draft_preserves_text(self):
        proc, window, output = self.popup()
        _, _, _, height = self.geometry(window)
        self.click(window, 110, height - 146)
        self.type("from popup before board")
        self.assertTrue(await_file(self.root / "typing"))
        (self.root / "board_draft").write_text("1", encoding="utf-8")
        value = self.result(proc, output)
        self.assertIn("from popup before board", Path(value["draft"]).read_text(encoding="utf-8-sig"))

    def test_open_link_uses_fake_command(self):
        self.opener = self.root / "fake-open"
        self.opener.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$ASK_POPUP_OPEN_LOG"\n', encoding="utf-8")
        self.opener.chmod(0o700)
        proc, window, output = self.popup(text="링크: [확인](https://example.com/ask-me)")
        time.sleep(.5)
        self.click(window, 66, 88)
        self.assertTrue(await_file(self.root / "opened.txt"), "Link click did not open")
        self.assertIn("https://example.com/ask-me", (self.root / "opened.txt").read_text())
        self.key("Escape")
        self.assertEqual(self.result(proc, output), {"closed": True})

    def visual_popup(self, script):
        """A popup whose question holds a visual (an iframe) that runs script; the fake opener logs any open."""
        self.opener = self.root / "fake-open"
        self.opener.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$ASK_POPUP_OPEN_LOG"\n', encoding="utf-8")
        self.opener.chmod(0o700)
        (self.root / "vis.html").write_text(
            '<body style="margin:0;background:#2a6"><div id="d">visual</div><script>' + script + '</script></body>',
            encoding="utf-8")
        with unittest.mock.patch.dict(os.environ, {"ORCA_CHAT_SCRATCH_DIR": str(self.root)}):
            return self.popup(text='그림:\n\n::orca-visual{file="vis.html" title="그림"}')

    def assert_visual_did_nothing(self, proc, window, output):
        # Long enough for the iframe's script to run; the popup must still be open and nothing opened.
        time.sleep(2)
        self.assertIsNone(proc.poll(), "A message from the iframe ended the popup")
        self.assertFalse((self.root / "opened.txt").exists(), "A message from the iframe opened a link")
        self.click(window, 573, 26)
        stdout, stderr = proc.communicate(timeout=12)
        self.assertEqual(proc.returncode, 0, stderr.decode("utf-8", "replace")[-1000:])
        self.assertEqual(json.loads(output.read_text(encoding="utf-8")), {"closed": True})
        # The line shows the iframe's script did run (the visual still works) and its message was dropped.
        self.assertIn("ignored a message from a frame other than the popup page", stderr.decode("utf-8", "replace"))

    IFRAME_ASKS = ('[{type:"send",answer:"from iframe"},{type:"skip"},{type:"close"},'
                   '{type:"open",target:"https://example.com/from-iframe"},{type:"fold"},{type:"size",h:900}]')

    def test_iframe_cannot_answer_through_bridge(self):
        # The page's own way to talk to the popup. Without the bridge in the iframe, the probe after it shows the script ran.
        proc, window, output = self.visual_popup(
            "var asks = " + self.IFRAME_ASKS + ";"
            "asks.forEach(function (a) { try { window.chrome.webview.postMessage(JSON.stringify(a)); } catch (e) {} });"
            "window.webkit.messageHandlers.askMe.postMessage('probe');")
        self.assert_visual_did_nothing(proc, window, output)

    def test_iframe_cannot_answer_by_calling_the_handler(self):
        # Straight to WebKit's handler, without the bridge; also with a guessed key and in the page's message shape.
        proc, window, output = self.visual_popup(
            "var h = window.webkit.messageHandlers.askMe, asks = " + self.IFRAME_ASKS + ";"
            "asks.forEach(function (a) { var m = JSON.stringify(a); h.postMessage(m); h.postMessage('0'.repeat(32) + m); });")
        self.assert_visual_did_nothing(proc, window, output)

    def test_real_clipboard_image_attachment(self):
        image = self.root / "image.png"
        image.write_bytes(PNG)
        helper = subprocess.Popen(["xclip", "-selection", "clipboard", "-quiet",
                                   "-t", "image/png", "-i", str(image)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.processes.append(helper)
        time.sleep(.2)
        offered = subprocess.check_output(["xclip", "-selection", "clipboard", "-o", "-t", "image/png"], timeout=4)
        self.assertEqual(offered, PNG)
        proc, window, output = self.popup()
        _, _, _, height = self.geometry(window)
        self.click(window, 115, height - 146)
        self.key("ctrl+v")
        self.assertTrue(await_file(self.root / "typing"), "Pasted image did not update draft")
        time.sleep(.4)
        self.key("ctrl+Return")
        value = self.result(proc, output)
        self.assertIn("[첨부 사진]", value["answer"])
        saved = list(self.root.glob("*.png"))
        self.assertGreaterEqual(len(saved), 2, value)
        self.assertEqual(saved[-1].read_bytes(), PNG)

    def test_web_process_crash_exits_three_and_restores_draft(self):
        proc, window, output = self.popup(_test={"crash_after_ms": 5000})
        _, _, _, height = self.geometry(window)
        self.click(window, 110, height - 146)
        self.type("recover this work")
        self.assertTrue(await_file(self.root / "typing"))
        stdout, stderr = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 3, stderr.decode("utf-8", "replace"))
        self.assertFalse(output.exists())
        restored = json.loads((self.root / "restore.json").read_text(encoding="utf-8"))
        self.assertEqual(restored["text"], "recover this work")
        self.assertTrue(list(self.root.glob("draft_*.txt")))

    def test_no_display_and_check(self):
        env = dict(os.environ)
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        fail = run(sys.executable, str(HERE / "ask_popup_gtk.py"), "no.json", "out.json",
                   env=env, check=False)
        self.assertEqual(fail.returncode, 3)
        self.assertIn("DISPLAY", fail.stderr)
        good = run(sys.executable, str(HERE / "ask_popup_gtk.py"), "--check")
        self.assertIn("available", good.stdout)

    def test_fold_icon_mouse_and_external_unfold(self):
        marker = self.root / "fold.min"
        unfold = self.root / "fold.open"
        proc, window, output = self.popup(fold=str(marker), unfold=str(unfold))
        self.click(window, 530, 24)
        self.assertTrue(await_file(marker), "Fold marker absent after real mouse click")
        self.assertTrue(await_width(lambda: self.geometry(window)[2], 52), self.geometry(window))
        entry = json.loads((self.root / "popup1.place").read_text(encoding="utf-8"))
        self.assertTrue(entry["Folded"])
        self.assertEqual(entry["Height"], 52)
        self.assertEqual(marker.read_text(encoding="utf-8"), "0")
        self.screenshot(window, "접힌 아이콘.png", min_bytes=1200)
        unfold.write_text("1", encoding="utf-8")
        self.assertTrue(await_width(lambda: self.geometry(window)[2], 600))
        self.assertFalse(marker.exists())
        self.assertFalse(unfold.exists())
        self.assertFalse(json.loads((self.root / "popup1.place").read_text())["Folded"])
        _, _, _, height = self.geometry(window)
        self.click(window, 115, height - 146)
        self.type("after unfolding")
        self.key("ctrl+Return")
        self.assertEqual(self.result(proc, output), {"answer": "after unfolding"})
        self.assertFalse((self.root / "popup1.place").exists())

    def test_simultaneous_popups_stack_and_cleanup(self):
        first, first_window, first_out = self.popup()
        second, second_window, second_out = self.popup()
        x1, y1, w1, h1 = self.geometry(first_window)
        x2, y2, w2, h2 = self.geometry(second_window)
        self.assertEqual(x1, x2)
        self.assertLessEqual(y2 + h2 + 8, y1, ((x1, y1, w1, h1), (x2, y2, w2, h2)))
        a = json.loads((self.root / "popup1.place").read_text(encoding="utf-8"))
        b = json.loads((self.root / "popup2.place").read_text(encoding="utf-8"))
        self.assertEqual(set(a), {"Top", "Bottom", "Height", "Pid", "Test", "Folded", "Column"})
        self.assertEqual(a["Bottom"] - a["Top"], a["Height"])
        self.assertEqual(a["Pid"], first.pid)
        self.assertEqual(b["Pid"], second.pid)
        self.assertEqual(b["Column"], 0)
        self.click(second_window, 572, 25)
        self.assertEqual(self.result(second, second_out), {"closed": True})
        self.assertFalse((self.root / "popup2.place").exists())
        self.click(first_window, 572, 25)
        self.assertEqual(self.result(first, first_out), {"closed": True})
        self.assertFalse((self.root / "popup1.place").exists())

    def test_folded_icons_never_cover_an_open_popup(self):
        long = "Long question.\n\n" + ("Please read this paragraph. " * 12 + "\n\n") * 9
        shown = [self.popup(text=long), self.popup(fold=str(self.root / "a.min")), self.popup(fold=str(self.root / "b.min"))]
        for _, window, _ in shown[1:]:
            self.click(window, 530, 24)
            time.sleep(.5)
            self.assertEqual(self.geometry(window)[2:], (52, 52))
        boxes = [self.geometry(window) for _, window, _ in shown]
        for i, (ax, ay, aw, ah) in enumerate(boxes):
            for bx, by, bw, bh in boxes[i + 1:]:
                self.assertTrue(ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay, boxes)

    def test_header_drag_moves_window_and_remains_there(self):
        proc, window, output = self.popup()
        x, y, _, _ = self.geometry(window)
        run("xdotool", "mousemove", str(x + 240), str(y + 24))
        run("xdotool", "mousedown", "1")
        time.sleep(.3)
        run("xdotool", "mousemove", "--sync", str(x + 65), str(y - 100))
        time.sleep(.3)
        run("xdotool", "mouseup", "1")
        time.sleep(.3)
        x2, y2, _, _ = self.geometry(window)
        self.assertLess(x2, x - 60, (x, y, x2, y2))
        self.assertLess(y2, y - 40, (x, y, x2, y2))
        _, _, _, height = self.geometry(window)
        self.click(window, 105, height - 146)
        self.type("typing after moving")
        time.sleep(.4)
        self.assertEqual(self.geometry(window)[:2], (x2, y2),
                         "Editing moved a manually dragged window")
        self.key("Escape")
        self.assertEqual(self.result(proc, output), {"closed": True})

    def test_double_scale_window_and_content(self):
        proc, window, output = self.popup(_test={"scale": 2})
        x, y, width, height = self.geometry(window)
        self.assertEqual(width, 1200, (x, y, width, height))
        self.assertGreaterEqual(height, 600)
        self.assertLessEqual(height, 850)
        self.screenshot(window, "2배 배율.png")
        self.click(window, width - 42, 50)
        self.assertEqual(self.result(proc, output), {"closed": True})

    def test_reservation_resize_keeps_bottom_and_avoids_overlap(self):
        first = self.root / "first.place"
        second = self.root / "second.place"
        one = ask_popup_gtk.reserve_place(first, 200, 16, 984, 8, test=True)
        two = ask_popup_gtk.reserve_place(second, 200, 16, 984, 8, test=True)
        resized = ask_popup_gtk.reserve_place(first, 500, 16, 984, 8, resize=True, test=True)
        self.assertEqual(one["Bottom"], resized["Bottom"])
        self.assertGreaterEqual(resized["Top"], two["Bottom"] + 8)
        self.assertEqual(resized["Height"], 200)
        self.assertEqual(json.loads(first.read_text()), resized)
        ask_popup_gtk.clear_place(first)
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())

    def test_limited_workarea_uses_another_column(self):
        first, first_window, first_out = self.popup(_test={"workh": 450})
        second, second_window, second_out = self.popup(_test={"workh": 450})
        x1, y1, w1, h1 = self.geometry(first_window)
        x2, y2, w2, h2 = self.geometry(second_window)
        self.assertGreaterEqual(x1 - x2, 600)
        self.assertEqual(json.loads((self.root / "popup1.place").read_text())["Column"], 0)
        self.assertEqual(json.loads((self.root / "popup2.place").read_text())["Column"], 1)
        self.click(second_window, 572, 25)
        self.assertEqual(self.result(second, second_out), {"closed": True})
        self.click(first_window, 572, 25)
        self.assertEqual(self.result(first, first_out), {"closed": True})

    def test_content_height_changes_with_question_length(self):
        short, sw, so = self.popup(text="짧은 질문")
        short_height = self.geometry(sw)[3]
        self.click(sw, 573, 25)
        self.result(short, so)
        long, lw, lo = self.popup(text="상세 질문에 답해 주세요.\n\n" + ("문단 내용을 확인해 주세요. " * 12 + "\n\n") * 9)
        long_height = self.geometry(lw)[3]
        self.assertGreater(long_height, short_height, (short_height, long_height))
        # The popup stops at 85% of the work area. GTKWorkareaTests checks it with a work area smaller than the screen.
        self.assertLessEqual(long_height, int(workarea_height() * .85))
        slot = json.loads((self.root / "popup2.place").read_text())
        self.assertEqual(slot["Height"], long_height)
        self.click(lw, 573, 25)
        self.result(long, lo)

    def test_concurrent_reservations_hold_separate_slots(self):
        code = ("import sys,time; from pathlib import Path; "
                "from ask_popup_gtk import reserve_place; "
                "reserve_place(sys.argv[1], 200, 0, 420, 8, columns=2, test=True); "
                "time.sleep(6)")
        paths = [self.root / ("concurrent" + str(i) + ".place") for i in range(3)]
        for path in paths:
            proc = subprocess.Popen([sys.executable, "-c", code, str(path)],
                                    cwd=str(HERE), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.processes.append(proc)
        for path in paths:
            self.assertTrue(await_file(path), "Missing reserved slot: " + str(path))
        slots = [json.loads(path.read_text()) for path in paths]
        self.assertEqual(len({(s["Top"], s["Column"]) for s in slots}), 3, slots)
        self.assertTrue(all(s["Test"] for s in slots))


class GTKWorkareaTests(GTKHelpers, unittest.TestCase):
    """A panel-like 200px top margin makes the work area smaller than the screen."""
    RC = ('<?xml version="1.0"?><openbox_config xmlns="http://openbox.org/3.4/rc">'
          "<margins><top>200</top><bottom>0</bottom><left>0</left><right>0</right></margins></openbox_config>")

    def test_height_limit_uses_work_area_not_screen(self):
        screen_h = int(re.search(r"dimensions:\s+\d+x(\d+)", run("xdpyinfo", timeout=5).stdout).group(1))
        until = time.monotonic() + 5
        while workarea_height() != screen_h - 200 and time.monotonic() < until:
            time.sleep(.1)
        self.assertEqual(workarea_height(), screen_h - 200, "openbox did not apply the 200px margin")
        long, window, output = self.popup(text="상세 질문에 답해 주세요.\n\n" + ("문단 내용을 확인해 주세요. " * 12 + "\n\n") * 9)
        self.assertEqual(self.geometry(window)[3], int((screen_h - 200) * .85))
        self.click(window, 573, 25)
        self.result(long, output)


if __name__ == "__main__":
    unittest.main()
