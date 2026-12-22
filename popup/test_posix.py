"""POSIX lock, cancellation and process tests without opening a window."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import ask_config
import ask_popup
import ask_settings
import lifecycle
import live
import manage_hooks
import opencode
from popup_session import PopupSession


@unittest.skipIf(os.name == "nt", "POSIX only")
class PosixTests(unittest.TestCase):
    def test_bundled_cli_is_asked_when_orca_is_not_on_the_path(self):
        root = Path(tempfile.mkdtemp(prefix="ask_cli_"))
        self.addCleanup(__import__("shutil").rmtree, root)
        reply = json.dumps({"result": {"plugins": [{"pluginKey": "x.ask-popup", "status": "running"}]}})
        places = {"linux": ("orca-app/orca-ide", "orca-app/resources/bin/orca-ide"),
                  "darwin": ("Orca.app/Contents/Frameworks/Orca Helper.app/Contents/MacOS/Orca Helper",
                             "Orca.app/Contents/Resources/bin/orca")}
        for platform, (exe, cli) in places.items():
            with self.subTest(platform=platform):
                target = root / cli
                target.parent.mkdir(parents=True)
                target.write_text("#!/bin/sh\necho '" + reply + "'\n")
                target.chmod(0o755)
                with patch.object(lifecycle.sys, "platform", platform), \
                        patch.object(lifecycle.shutil, "which", return_value=None):
                    self.assertIs(lifecycle.plugin_on({"exe": str(root / exe)}), True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ask_posix_")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.runtime = self.base / "runtime"
        self.runtime.mkdir(mode=0o700)
        self.env_patch = patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.runtime)})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.lock_patch = patch.object(live, "_POSIX_LOCK_ROOT", str(self.runtime))
        self.lock_patch.start()
        self.addCleanup(self.lock_patch.stop)
        self.live_patch = patch.object(ask_config, "LIVE", self.base / "live")
        self.live_patch.start()
        self.addCleanup(self.live_patch.stop)
        ask_config.LIVE.mkdir()

    def isolated(self, code):
        return "import live; live._POSIX_LOCK_ROOT = " + repr(str(self.runtime)) + "; " + code

    def child(self, code, *args):
        return subprocess.run([sys.executable, "-c", self.isolated(code), *map(str, args)],
                              cwd=str(Path(__file__).parent), capture_output=True,
                              text=True, timeout=8, env=os.environ.copy())

    def holder(self, code, sid):
        ready = self.base / (uuid4().hex + ".ready")
        child = subprocess.Popen([sys.executable, "-c", self.isolated(code), sid, str(ready), str(ask_config.LIVE)],
                                 cwd=str(Path(__file__).parent), stdout=subprocess.DEVNULL,
                                 stderr=subprocess.PIPE, env=os.environ.copy())
        self.addCleanup(self.stop, child)
        until = time.monotonic() + 8
        while not ready.exists() and child.poll() is None and time.monotonic() < until:
            time.sleep(0.02)
        if not ready.exists():
            self.stop(child)
            self.fail("Holder never acquired the lock")
        return child

    @staticmethod
    def stop(child):
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
        child.stderr.close()
        if child.stdout:
            child.stdout.close()

    def test_session_duplicate_cancel_and_reopen(self):
        sid, other = uuid4().hex, uuid4().hex
        with PopupSession(sid) as first, PopupSession(other) as second:
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            self.assertTrue(first.alive())
            with PopupSession(sid) as duplicate:
                self.assertIsNone(duplicate)
            probe = self.child("from popup_session import PopupSession; import sys; "
                               "s=PopupSession(sys.argv[1]); "
                               "print('duplicate' if s.alive() else 'missing'); print(s.cancel())", sid)
            self.assertEqual(probe.returncode, 0, probe.stderr)
            self.assertEqual(probe.stdout.splitlines(), ["duplicate", "True"])
            self.assertTrue(first.cancelled())
            self.assertFalse(second.cancelled())
        self.assertFalse(PopupSession(sid).alive())
        self.assertFalse(PopupSession(sid).cancel())
        with PopupSession(sid) as again:
            self.assertIsNotNone(again)
            self.assertFalse(again.cancelled())

    def test_crashed_session_releases_lock_and_stale_cancel(self):
        sid = uuid4().hex
        script = ("from popup_session import PopupSession; from pathlib import Path; "
                  "import sys,time; "
                  "s=PopupSession(sys.argv[1]); "
                  "with s: Path(sys.argv[2]).write_text('ready'); time.sleep(30)")
        # A compound with statement needs a newline after the setup.
        script = script.replace("with s:", "\nwith s:")
        child = self.holder(script, sid)
        self.assertTrue(PopupSession(sid).alive())
        self.assertTrue(PopupSession(sid).cancel())
        self.stop(child)
        self.assertFalse(PopupSession(sid).alive())
        live.path(sid, "typing").write_text("stale", encoding="utf-8")
        with PopupSession(sid) as recovered:
            self.assertIsNotNone(recovered)
            self.assertFalse(recovered.cancelled())
            self.assertFalse(live.path(sid, "typing").exists())

    def test_session_shared_across_runtime_environments(self):
        sid = uuid4().hex
        alternate = self.base / "other-runtime"
        alternate.mkdir(mode=0o700)
        script = ("import sys,time; from pathlib import Path; from popup_session import PopupSession; "
                  "\nwith PopupSession(sys.argv[1]) as session:\n"
                  " Path(sys.argv[2]).write_text('ready'); time.sleep(30)")
        holder = self.holder(script, sid)
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(alternate)}):
            other = PopupSession(sid)
            self.assertTrue(other.alive())
            self.assertTrue(other.cancel())
            contender = self.child("from popup_session import PopupSession; import sys; "
                                   "\nwith PopupSession(sys.argv[1]) as session: "
                                   "print('acquired' if session else 'blocked')", sid)
            self.assertEqual(contender.returncode, 0, contender.stderr)
            self.assertEqual(contender.stdout.strip(), "blocked")
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
            self.assertTrue(PopupSession(sid).alive())
            self.assertTrue(PopupSession(sid).cancel())
        self.stop(holder)
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
            self.assertFalse(PopupSession(sid).alive())
            with PopupSession(sid) as recovered:
                self.assertIsNotNone(recovered)
                self.assertFalse(recovered.cancelled())

    def test_live_lock_across_processes_and_crash(self):
        sid = uuid4().hex
        script = ("from pathlib import Path; import sys,time; import live,ask_config; "
                  "ask_config.LIVE=Path(sys.argv[3]); "
                  "with live.locked(sys.argv[1]): Path(sys.argv[2]).write_text('ready'); time.sleep(30)")
        child = self.holder(script.replace("with live.locked", "\nwith live.locked"), sid)
        self.assertIsNone(child.poll())
        # This probe must be unable to acquire the same live lock while the holder runs.
        script = ("import live,ask_config,sys; from pathlib import Path; "
                  "ask_config.LIVE=Path(sys.argv[2]); "
                  "\nwith live.locked(sys.argv[1]): print('acquired')")
        contender = subprocess.Popen([sys.executable, "-c", self.isolated(script), sid, str(ask_config.LIVE)],
                                     cwd=str(Path(__file__).parent), stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, env=os.environ.copy())
        self.addCleanup(self.stop, contender)
        time.sleep(0.2)
        self.assertIsNone(contender.poll())
        self.assertIsNone(child.poll())
        self.stop(child)
        output, error = contender.communicate(timeout=5)
        self.assertEqual(contender.returncode, 0, error)
        self.assertEqual(output.strip(), "acquired")
        with live.locked(sid):
            waiter = subprocess.Popen([sys.executable, "-c", self.isolated(script), sid, str(ask_config.LIVE)],
                                      cwd=str(Path(__file__).parent), stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True, env=os.environ.copy())
            self.addCleanup(self.stop, waiter)
            time.sleep(0.2)
            self.assertIsNone(waiter.poll())
        stdout, stderr = waiter.communicate(timeout=5)
        self.assertEqual(waiter.returncode, 0, stderr)
        self.assertEqual(stdout.strip(), "acquired")

    def test_live_lock_shared_across_runtime_environments(self):
        sid = uuid4().hex
        alternate = self.base / "other-runtime"
        alternate.mkdir(mode=0o700)
        script = ("import sys,time; from pathlib import Path; import ask_config,live; "
                  "ask_config.LIVE=Path(sys.argv[3]); "
                  "\nwith live.locked(sys.argv[1]): Path(sys.argv[2]).write_text('ready'); time.sleep(30)")
        holder = self.holder(script, sid)
        contender_code = ("import sys; from pathlib import Path; import ask_config,live; "
                          "ask_config.LIVE=Path(sys.argv[2]); "
                          "\nwith live.locked(sys.argv[1]): print('acquired',flush=True)")
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(alternate)}):
            contender = subprocess.Popen([sys.executable, "-c", self.isolated(contender_code), sid, str(ask_config.LIVE)],
                                         cwd=str(Path(__file__).parent), stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, env=os.environ.copy())
            self.addCleanup(self.stop, contender)
            time.sleep(0.2)
            self.assertIsNone(contender.poll())
        self.stop(holder)
        stdout, stderr = contender.communicate(timeout=5)
        self.assertEqual(contender.returncode, 0, stderr)
        self.assertEqual(stdout.strip(), "acquired")

    def test_two_processes_racing_for_one_session(self):
        sid = uuid4().hex
        start = self.base / "start"
        script = ("import sys,time; from pathlib import Path; from popup_session import PopupSession; "
                  "start=Path(sys.argv[2]); "
                  "\nwhile not start.exists(): time.sleep(.01)\n"
                  "with PopupSession(sys.argv[1]) as session:\n"
                  " print('won' if session else 'lost',flush=True)\n"
                  " if session: time.sleep(.5)")
        children = [subprocess.Popen([sys.executable, "-c", self.isolated(script), sid, str(start)],
                                     cwd=str(Path(__file__).parent), stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, env=os.environ.copy()) for _ in range(2)]
        for child in children:
            self.addCleanup(self.stop, child)
        start.touch()
        results = [child.communicate(timeout=5) for child in children]
        for child, (_, error) in zip(children, results):
            self.assertEqual(child.returncode, 0, error)
        self.assertEqual(sorted(output.strip() for output, _ in results), ["lost", "won"])

    def test_log_skips_a_fifo_symlink_or_foreign_file_at_its_shared_path(self):
        root = Path(tempfile.mkdtemp(prefix="ask_logpath_"))
        self.addCleanup(__import__("shutil").rmtree, root)
        fifo, target, link = root / "fifo", root / "target", root / "link"
        os.mkfifo(fifo)
        target.write_text("keep", encoding="utf-8")
        link.symlink_to(target)
        for path in (fifo, link):
            started = time.monotonic()
            self.assertIsNone(ask_popup.own_file(str(path)), path.name)
            self.assertLess(time.monotonic() - started, 1, "opening must not wait for a reader")
        for name in ("fifo", "link"):
            log = root / name
            with patch.object(ask_popup, "LOG", str(log)):
                started = time.monotonic()
                ask_popup.log("line")  # The FIFO or link at the log path itself: never blocks or writes through it.
                self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")
        fd = ask_popup.own_file(str(root / "new.log"))
        self.assertIsNotNone(fd)
        os.close(fd)

    def test_private_lock_directory(self):
        with PopupSession(uuid4().hex):
            lock_dir = Path(live.posix_lock_dir())
            self.assertEqual(lock_dir.stat().st_mode & 0o777, 0o700)
            self.assertEqual(lock_dir.stat().st_uid, os.getuid())
            self.assertTrue(all(p.stat().st_mode & 0o077 == 0 for p in lock_dir.iterdir()))
        os.chmod(lock_dir, 0o755)
        with self.assertRaises(PermissionError):
            PopupSession(uuid4().hex).__enter__()

    def test_program_of_running_and_exited_process(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            if sys.platform == "darwin":
                time.sleep(1)  # Apple's python3 turns itself into the Python.app inside its framework.
            exe = lifecycle.program_of(process.pid)
            self.assertTrue(exe)
            if sys.platform == "darwin":
                self.assertIn("python", Path(exe).name.lower())
            else:
                self.assertTrue(os.path.samefile(exe, sys.executable))
            self.assertTrue(lifecycle.orca_running({"pid": process.pid, "exe": exe}))
            self.assertFalse(lifecycle.orca_running({"pid": process.pid, "exe": str(self.base / "other")}))
        finally:
            process.kill()
            process.wait(timeout=5)
        self.assertEqual(lifecycle.program_of(process.pid), "")
        self.assertEqual(lifecycle.program_of(-1), "")
        self.assertEqual(lifecycle.program_of("not-a-pid"), "")

    @unittest.skipUnless(sys.platform == "linux", "reads /proc")
    def test_linux_screen_is_found_through_the_same_orca(self):
        child = subprocess.Popen(["sleep", "30"], env={"DISPLAY": ":9", "SECRET": "no", "PATH": os.environ["PATH"]})
        try:
            time.sleep(0.2)
            with patch.dict(os.environ, clear=False), \
                 patch.object(lifecycle, "read_alive", return_value={"pid": os.getpid()}):
                for name in ("DISPLAY", "WAYLAND_DISPLAY", "SECRET"):
                    os.environ.pop(name, None)
                lifecycle.use_screen()
                self.assertEqual(os.environ.get("DISPLAY"), ":9")
                self.assertNotIn("SECRET", os.environ)
                os.environ["DISPLAY"] = ":1"  # One that is already there stays.
                lifecycle.use_screen()
                self.assertEqual(os.environ["DISPLAY"], ":1")
        finally:
            child.kill()
            child.wait()

    def test_mac_helper_belongs_to_the_running_app(self):
        app = self.base / "Orca.app" / "Contents"
        main, helper = app / "MacOS" / "Orca", app / "Frameworks" / "Orca Helper.app" / "Contents" / "MacOS" / "Orca Helper"
        with patch.object(sys, "platform", "darwin"), patch.object(lifecycle, "program_of", return_value=str(main)):
            main.parent.mkdir(parents=True)
            (self.base / "Other.app").mkdir()
            self.assertTrue(lifecycle.orca_running({"pid": 1, "exe": str(helper)}))
            self.assertFalse(lifecycle.orca_running({"pid": 1, "exe": str(self.base / "Other.app" / "Contents" / "MacOS" / "Orca")}))

    def fake_window(self, exit_code=0):
        """Replace the renderer with a Python process that only reads and writes JSON."""
        original = subprocess.Popen
        commands = []
        seen = self.base / "seen-spec.json"
        code = (
            "import json,sys; from pathlib import Path; "
            "spec=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')); "
            "Path(sys.argv[3]).write_text(json.dumps(spec),encoding='utf-8'); "
            + ("Path(spec['restore']).write_text(json.dumps({'text':'unsent draft'})); sys.exit(3)" if exit_code == 3 else
               "Path(sys.argv[2]).write_text(json.dumps({'answers':{'0':'Chosen'}}),encoding='utf-8')")
        )

        def start(command, **kwargs):
            commands.append(command)
            return original([sys.executable, "-c", code, command[-2], command[-1], str(seen)], **kwargs)

        return start, commands, seen

    def test_question_answer_through_fake_linux_window(self):
        start, commands, seen = self.fake_window()
        local = self.base / "settings.json"
        with patch.object(ask_config, "HISTORY", self.base / "history"), \
             patch.object(ask_config, "LOCAL", local), \
             patch.object(ask_config, "LAST_CALL", self.base / "lastcall"), \
             patch.object(ask_popup, "LOG", str(self.base / "log")), \
             patch.object(lifecycle, "inactive", return_value=False), \
             patch.object(ask_popup, "idle_sec", return_value=0), \
             patch.object(ask_popup, "front_exe", return_value=""), \
             patch.object(ask_popup, "away_supported", return_value=True), \
             patch.object(ask_popup.sys, "platform", "linux"), \
             patch.object(ask_popup.subprocess, "Popen", side_effect=start), \
             patch.object(sys, "argv", ["ask_popup.py", "ask"]), \
             patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps({
                 "session_id": uuid4().hex, "cwd": str(self.base), "agent": "Codex", "reply": True,
                 "questions": [{"question": "Choose?", "options": [{"label": "Chosen"}]}]
             }).encode()))):
            stdout = io.StringIO()
            with patch.object(sys, "stdout", stdout):
                self.assertEqual(ask_popup.main(), 0)
        self.assertEqual(json.loads(stdout.getvalue()), {"answers": [["Chosen"]]})
        self.assertEqual(commands[0][0], "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else "python3")
        self.assertTrue(commands[0][1].endswith("ask_popup_gtk.py"))
        spec = json.loads(seen.read_text(encoding="utf-8"))
        self.assertEqual(spec["owner_pid"], os.getpid())
        self.assertNotIn("owner_event", spec)
        self.assertEqual(spec["questions"][0]["question"], "Choose?")

    def test_fake_mac_window_and_code_three(self):
        spec = {"mode": "text", "text": "Question?", "labels": ask_config.LABELS["en"],
                "who": "Test", "wait_sec": 2, "away_sec": 0, "attach_dir": str(self.base)}
        with patch.object(ask_popup, "LOG", str(self.base / "log")), \
             patch.object(ask_popup, "mode", "test", create=True), \
             patch.object(sys, "platform", "darwin"):
            start, commands, seen = self.fake_window()
            with patch.object(ask_popup.subprocess, "Popen", side_effect=start):
                self.assertEqual(ask_popup.run_ui(spec)["answers"], {"0": "Chosen"})
            self.assertEqual(commands[0][:3], ["/usr/bin/osascript", "-l", "JavaScript"])
            self.assertTrue(commands[0][3].endswith("ask_popup_mac.js"))
            self.assertEqual(json.loads(seen.read_text(encoding="utf-8"))["owner_pid"], os.getpid())
            start, commands, _ = self.fake_window(exit_code=3)
            with patch.object(ask_popup.subprocess, "Popen", side_effect=start):
                saved = ask_popup.run_ui(spec)
            self.assertTrue(saved["draft"].endswith(".txt"))
            self.assertIn("unsent draft", Path(saved["draft"]).read_text(encoding="utf-8-sig"))
            self.assertEqual(len(commands), 1)  # No PowerShell fallback.

    def test_posix_hook_command_and_opencode_template(self):
        settings = self.base / "claude.json"
        with patch.object(manage_hooks, "DISPLACED", self.base / "displaced.json"), \
             patch.object(manage_hooks, "REGISTERED", self.base / "registered"):
            changed, _, _ = manage_hooks.change(settings, True)
            self.assertTrue(changed)
            self.assertEqual(sum(manage_hooks.status(settings)["ours"].values()), 4)
            commands = [hook["command"] for groups in json.loads(settings.read_text())["hooks"].values()
                        for group in groups for hook in group["hooks"]]
            self.assertTrue(all("ask_popup.py" in command for command in commands))
            self.assertFalse(any("args" in hook for groups in json.loads(settings.read_text())["hooks"].values()
                                 for group in groups for hook in group["hooks"]))
            manage_hooks.change(settings, False)
            self.assertEqual(sum(manage_hooks.status(settings)["ours"].values()), 0)
        self.assertIn('"darwin", "linux"', opencode.wanted())
        with patch.object(opencode, "target", return_value=self.base / "plugins" / "ask-me.js"):
            opencode.install()
            self.assertTrue(opencode.installed())
            opencode.uninstall()
            self.assertFalse(opencode.installed())
        self.assertEqual(ask_settings.exe_name("Orca"), "Orca")

    def test_unknown_idle_and_front_are_not_skipped(self):
        with patch.dict(os.environ, {"DISPLAY": ""}), patch.object(sys, "platform", "linux"):
            self.assertEqual(ask_popup.idle_sec(), 0)
            self.assertEqual(ask_popup.front_exe(), "")
        with patch.object(sys, "platform", "darwin"), \
             patch.object(ask_popup.subprocess, "run") as execute:
            execute.return_value.stdout = '    |   "HIDIdleTime" = 5000000000'
            self.assertEqual(ask_popup.idle_sec(), 5)
            execute.return_value.stdout = ""
            self.assertEqual(ask_popup.front_exe(), "")

    def test_x11_window_pid_and_mac_front_app(self):
        def xprop(command, **_):
            value = ("_NET_ACTIVE_WINDOW(WINDOW): window id # 0x123" if "-root" in command else
                     "_NET_WM_PID(CARDINAL) = " + str(os.getpid()))
            return SimpleNamespace(stdout=value, returncode=0)

        with patch.dict(os.environ, {"DISPLAY": ":test"}), \
             patch.object(sys, "platform", "linux"), \
             patch.object(Path, "read_text", return_value="Orca\n"), \
             patch.object(ask_popup.subprocess, "run", side_effect=xprop):
            self.assertEqual(ask_popup.front_exe(), "orca")

        def mac(command, **_):
            value = "ASN:0x0-0xabc" if command[1] == "front" else 'name = "Orca"'
            return SimpleNamespace(stdout=value, returncode=0)

        with patch.object(sys, "platform", "darwin"), \
             patch.object(ask_popup.subprocess, "run", side_effect=mac):
            self.assertEqual(ask_popup.front_exe(), "orca")

    def test_mac_lsappinfo_display_name_and_asn(self):
        cases = [
            ("ASN:0x0-0xabc:", '"LSDisplayName"="Terminal"', "terminal", "ASN:0x0-0xabc:"),
            ("ASN:0x0-abc:", '"LSDisplayName"="Visual Studio Code"',
             "visual studio code", "ASN:0x0-0xabc:"),
            ("ASN:0x0-0xabc:", 'name = "Orca"', "orca", "ASN:0x0-0xabc:"),
        ]
        for front, details, expected, normalized in cases:
            with self.subTest(front=front, details=details):
                calls = []

                def mac(command, **_):
                    calls.append(command)
                    if command[1] == "front":
                        return SimpleNamespace(stdout=front, returncode=0)
                    return SimpleNamespace(stdout=details, returncode=0)

                with patch.object(sys, "platform", "darwin"), \
                     patch.object(ask_popup.subprocess, "run", side_effect=mac):
                    self.assertEqual(ask_popup.front_exe(), expected)
                self.assertEqual(calls, [
                    ["lsappinfo", "front"],
                    ["lsappinfo", "info", "-only", "name", normalized],
                ])

    def test_mac_running_apps_are_the_ones_with_a_dock_icon(self):
        listing = (' 1) "loginwindow" ASN:0x0-0x4004: \n    pid = 148 type="UIElement" flavor=3 \n\n'
                   '51) "Safari" ASN:0x0-0x60060: \n    bundleID="com.apple.Safari"\n    pid = 1552 type="Foreground" flavor=3 \n'
                   '52) "chronod" ASN:0x0-0x61061: \n    pid = 1600 type="BackgroundOnly" flavor=3 \n'
                   '71) "Orca" ASN:0x0-0x8c08c: (in front) \n    pid = 7860 type="Foreground" flavor=3 \n')
        with patch.object(sys, "platform", "darwin"), \
             patch.object(ask_settings.subprocess, "run", return_value=SimpleNamespace(stdout=listing, returncode=0)):
            self.assertEqual(ask_settings.running_apps(), ["Safari"])  # Never Orca: the switch decides for Orca.

    def test_mac_skip_front_app_from_lsappinfo(self):
        def mac(command, **_):
            output = "ASN:0x0-abc:" if command[1] == "front" else '"LSDisplayName"="Terminal"'
            return SimpleNamespace(stdout=output, returncode=0)

        spec = {"mode": "text", "text": "Question?"}
        cfg = ask_config.default_values()
        cfg.update(SKIP_FRONT=["Terminal"], IDLE_SKIP=0)
        with patch.object(sys, "platform", "darwin"), \
             patch.object(ask_popup.subprocess, "run", side_effect=mac), \
             patch.object(ask_popup, "config", cfg, create=True), \
             patch.object(ask_popup, "data", {"session_id": "test", "cwd": str(self.base)}, create=True), \
             patch.object(ask_popup, "mode", "ask", create=True), \
             patch.object(ask_config, "HISTORY", self.base / "history"), \
             patch.object(ask_popup, "board_put") as board, \
             patch.object(ask_popup, "run_ui", side_effect=AssertionError("Popup must be skipped")):
            self.assertIsNone(ask_popup.show(spec, None))
        board.assert_called_once_with(spec, False)


if __name__ == "__main__":
    unittest.main()
