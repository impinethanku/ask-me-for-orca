"""Placement and live-slot regression tests. No popup is shown."""
import ctypes
import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

import ask_config
import ask_popup


PLACE = Path(__file__).with_name("ask_popup_place.ps1")


def ps(script):
    return subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                           f". '{PLACE}'\n{script}"], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=35)


def read_place(path):
    """Read a popup's place record while the popup runs. open() doesn't let others delete the file meanwhile,
    so a popup that closed during the read couldn't remove its record."""
    import msvcrt
    from ctypes import wintypes
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    api.CreateFileW.restype = wintypes.HANDLE
    # GENERIC_READ, share read + write + delete, OPEN_EXISTING
    handle = api.CreateFileW(str(path), 0x80000000, 0x7, None, 3, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    with open(msvcrt.open_osfhandle(handle, os.O_RDONLY), encoding="utf-8") as record:
        return record.read()


def end_webviews(folder, timeout=10):
    """Close the WebView2 processes that use a profile under folder, before folder is deleted.
    WebView2 outlives powershell.exe, and if its profile is gone it shows an error window on screen."""
    probe = ("$f = $env:ASK_TEST_WV_FOLDER.TrimEnd('\\') + '\\'; "
             "Get-CimInstance Win32_Process -Filter \"Name='msedgewebview2.exe'\" | "
             "Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($f, [StringComparison]::OrdinalIgnoreCase) -ge 0 } | "
             "ForEach-Object { '{0} started={1:HH:mm:ss} threads={2} parent={3}({4}) {5}' -f $_.ProcessId, $_.CreationDate, "
             "$_.ThreadCount, $_.ParentProcessId, "
             "(Get-Process -Id $_.ParentProcessId -ErrorAction SilentlyContinue).ProcessName, $_.CommandLine }")
    env = {**os.environ, "ASK_TEST_WV_FOLDER": str(Path(folder).resolve())}
    history = []  # What was left and what taskkill said, for the message below.

    def alive():
        out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", probe], capture_output=True, text=True,
                             errors="replace", env=env, timeout=30, creationflags=0x08000000).stdout
        return {int(line.split()[0]): line for line in out.splitlines() if line.strip()}

    def note(what, lines):
        history.append("\n  ".join([f"{time.strftime('%H:%M:%S')} {what}", *lines]))

    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if not alive():
            return
        time.sleep(.5)
    left = alive()
    note(f"left after {timeout} s:", left.values())
    for pid in left:
        done = subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, text=True,
                              errors="replace", creationflags=0x08000000)
        note(f"taskkill {pid} exit={done.returncode}", (done.stdout + done.stderr).strip().splitlines())
    until = time.monotonic() + timeout  # On a busy PC a killed process can take seconds to go.
    while (still := alive()) and time.monotonic() < until:
        time.sleep(.5)
    if still:
        note("still there:", still.values())
        raise AssertionError(f"WebView2 processes still use the test profile: {list(still)}\n" + "\n".join(history))


def end_tree(proc):
    """Kill a popup and every process it started (WebView2 included) while the popup still runs.
    Once it has exited its tree can't be found; in these tests its only children are WebView2 processes
    (no link is opened), and end_webviews() closes those by their profile folder."""
    if proc.poll() is None:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, creationflags=0x08000000)


def setUpModule():
    """The WebView2 files are no longer in the repository: Orca's plugin downloads them into its app copy.
    Borrow that copy's files so the real window can open here."""
    here = Path(ask_popup.HERE, "wv2")
    installed = Path(os.environ.get("ASK_POPUP_HOME") or Path.home() / ".ask-popup-orca", "app", "wv2")
    if not (here / "WebView2Loader.dll").is_file() and installed.is_dir():
        shutil.copytree(installed, here, dirs_exist_ok=True)


@unittest.skipUnless(os.name == "nt", "Windows PowerShell placement")
class PopupPlaceTests(unittest.TestCase):
    def test_gap_search(self):
        cases = [
            (300, [], 700), (300, [(700, 1000)], 392),
            (200, [(300, 600)], 800), (300, [(400, 800)], 92),
            (100, [(800, 1000), (300, 600)], 692),
            (300, [(250, 1000)], None), (242, [(250, 1000)], 0),
            (200, [(300, 492), (500, 1000)], 92),
            (200, [(700, 1000), (600, 900)], 392),
        ]
        lines = []
        for h, taken, _ in cases:
            entries = ",".join("@{Top=%d;Bottom=%d}" % t for t in taken)
            lines.append(f"$r=Get-PopupTop -Height {h} -Top 0 -Bottom 1000 -Gap 8 -Taken @({entries}); "
                         "if($null -eq $r){'null'}else{[string]$r}")
        result = ps("\n".join(lines))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["null" if x[2] is None else str(x[2]) for x in cases])

    def test_dead_live_record_does_not_take_space(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp, "old")
            old.with_suffix(".place").write_text(json.dumps({"Top": 700, "Bottom": 1000,
                                                               "Pid": os.getpid(), "Test": False}), encoding="utf-8")
            old.with_suffix(".json").write_text("{}", encoding="utf-8")
            os.utime(old.with_suffix(".json"), (time.time() - 120, time.time() - 120))
            own = Path(tmp, "new.place")
            result = ps(f"$p=Reserve-PopupPlace -Path '{own}' -Height 300 -Top 0 -Bottom 1000 -Gap 8 -TestMode; $p.Top")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "700")
            self.assertEqual(json.loads(own.read_text(encoding="utf-8"))["Bottom"], 1000)

    def test_two_processes_reserve_different_slots(self):
        with tempfile.TemporaryDirectory() as tmp:
            procs = []
            for sid in ("a", "b"):
                marker = Path(tmp, sid + ".place")
                script = (f". '{PLACE}'\n$p=Reserve-PopupPlace -Path '{marker}' -Height 300 "
                          "-Top 0 -Bottom 1000 -Gap 8 -TestMode; $p.Top; Start-Sleep -Milliseconds 1300")
                procs.append(subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                              encoding="utf-8", errors="replace"))
            outputs = [p.communicate(timeout=25) for p in procs]
            for p, (_, err) in zip(procs, outputs):
                self.assertEqual(p.returncode, 0, err)
            self.assertEqual(set(out.strip() for out, _ in outputs), {"700", "392"}, repr(outputs))

    def test_full_stack_uses_the_next_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "taken.place").write_text(json.dumps({"Top": 400, "Bottom": 1000, "Pid": os.getpid(), "Test": True}), encoding="utf-8")
            own = Path(tmp, "own.place")
            call = f"Reserve-PopupPlace -Path '{own}' -Top 0 -Bottom 1000 -Gap 8 -TestMode -Columns 3"
            result = ps(f"$a={call} -Height 860; $b={call} -Height 900 -Resize; "
                        "'first='+$a.Column+','+$a.Top; 'grown='+$b.Column+','+$b.Top")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.split(), ["first=1,140", "grown=1,100"])

    @unittest.skipIf(os.environ.get("ASK_POPUP_HEADLESS") == "1", "Windows GUI")
    def test_fallback_window_does_not_cover_another_question(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            Path(tmp, "taken.place").write_text(json.dumps({"Top": 400, "Bottom": 1000, "Pid": os.getpid(), "Test": True}), encoding="utf-8")
            own, out = Path(tmp, "own.place"), Path(tmp, "answer.json")
            questions = [{"question": f"Question {i}?", "options": [{"label": "A"}, {"label": "B"}]} for i in range(14)]
            spec = ask_popup.popup_spec(ask_config.default_values(), {"mode": "questions", "questions": questions}, "my-app", "#fff")
            spec["_test"] = {"place": str(own), "workh": 1000, "eval":
                             f"$script:result = @{{ slot = [IO.File]::ReadAllText('{own}') }}; $form.Close()"}
            sp = Path(tmp, "spec.json")
            sp.write_text(json.dumps(spec), encoding="utf-8")
            subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                            "-File", str(PLACE.with_name("ask_popup_ui.ps1")), str(sp), str(out)], timeout=40, capture_output=True)
            slot = json.loads(json.loads(out.read_text(encoding="utf-8-sig"))["slot"])
            self.assertEqual((slot["Column"], slot["Bottom"]), (1, 1000))
            self.assertFalse(own.exists(), "the slot is free again after closing")

    def test_busy_lock_shows_the_question_without_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            own, ready = Path(tmp, "own.place"), Path(tmp, "ready")
            holder = subprocess.Popen(["powershell.exe", "-NoProfile", "-Command",
                                       "$m = New-Object Threading.Mutex($false, 'Local\\AskMePopupPlace_v1'); [void]$m.WaitOne(); "
                                       f"[IO.File]::WriteAllText('{ready}', ''); Start-Sleep 60"])
            try:
                until = time.monotonic() + 15
                while not ready.exists() and time.monotonic() < until:
                    time.sleep(.05)
                result = ps(f"$p=Reserve-PopupPlace -Path '{own}' -Height 300 -Top 0 -Bottom 1000 -Gap 8 -TestMode; $p.Top")
                self.assertEqual(result.stdout.strip(), "700", result.stderr)
                self.assertFalse(own.exists())
            finally:
                holder.kill()
                holder.wait()

    def test_growth_preserves_bottom_and_stops_at_popup_above(self):
        with tempfile.TemporaryDirectory() as tmp:
            above = Path(tmp, "above.place")
            above.write_text(json.dumps({"Top": 392, "Bottom": 700, "Pid": os.getpid(), "Test": True}), encoding="utf-8")
            own = Path(tmp, "own.place")
            result = ps(f"$a=Reserve-PopupPlace -Path '{own}' -Height 200 -Top 0 -Bottom 1000 -Gap 8 -TestMode; "
                        f"$b=Reserve-PopupPlace -Path '{own}' -Height 500 -Top 0 -Bottom 1000 -Gap 8 -TestMode -Resize; "
                        "'start='+$a.Top; 'grown='+$b.Top; 'bottom='+$b.Bottom; 'height='+$b.Height")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.split(), ["start=800", "grown=708", "bottom=1000", "height=292"])

    def test_fold_icon_claims_space(self):
        with tempfile.TemporaryDirectory() as tmp:
            taken = Path(tmp, "taken.place")
            taken.write_text(json.dumps({"Top": 250, "Bottom": 1000, "Pid": os.getpid(), "Test": True}), encoding="utf-8")
            own = Path(tmp, "fold.place")
            result = ps(f"$a=Reserve-PopupPlace -Path '{own}' -Height 300 -Top 0 -Bottom 1000 -Gap 8 -TestMode; "
                        f"$b=Reserve-PopupPlace -Path '{own}' -Height 52 -Top 0 -Bottom 1000 -Gap 8 -TestMode -Fold; "
                        "if($null -eq $a){'full'}; 'icon='+$b.Top; 'folded='+$b.Folded")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.split(), ["full", "icon=190", "folded=True"])

    @unittest.skipIf(os.environ.get("ASK_POPUP_HEADLESS") == "1", "Windows GUI")
    def test_unfolded_popup_stays_open_after_size_message(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            taken = Path(tmp, "taken.place")
            taken.write_text(json.dumps({"Top": 250, "Bottom": 1000, "Pid": os.getpid(), "Test": True}), encoding="utf-8")
            own, sp, out = (Path(tmp, name) for name in ("window.place", "spec.json", "answer.json"))
            page = """<!doctype html><script>
                let phase = 0;
                const post = m => chrome.webview.postMessage(JSON.stringify(m));
                chrome.webview.addEventListener('message', e => {
                  const m = typeof e.data === 'string' ? JSON.parse(e.data) : e.data;
                  if (m.type !== 'folded') return;
                  if (m.on && phase === 0) { phase = 1; setTimeout(() => post({type:'unfold'}), 250); }
                  else if (!m.on && phase === 1) {
                    phase = 2;
                    setTimeout(() => post({type:'size', h:350}), 250);
                    setTimeout(() => post({type:'close'}), 1800);
                  }
                });
                window.addEventListener('load', () => post({type:'size', h:300}));
                </script>"""
            spec = {"mode": "text", "title": "Popup placement test", "wait_sec": 25,
                    "fold": str(Path(tmp, "window.min")), "page": page,
                    "_test": {"place": str(own), "workh": 1000, "scale": 1,
                              "userDataFolder": str(Path(tmp, "wv2"))}}
            sp.write_text(json.dumps(spec), encoding="utf-8")
            proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                                     "-WindowStyle", "Hidden", "-File", str(PLACE.with_name("ask_popup_wv.ps1")),
                                     str(sp), str(out)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    env={**os.environ, "TEMP": tmp, "TMP": tmp},  # Its log goes here, for the message below.
                                    creationflags=0x08000000)
            seen = []
            try:
                try:
                    deadline = time.monotonic() + 28
                    while proc.poll() is None and time.monotonic() < deadline:
                        try:
                            slot = json.loads(read_place(own))
                            state = (slot["Folded"], slot["Top"], slot["Bottom"], slot["Height"])
                            if not seen or state != seen[-1]:
                                seen.append(state)
                        except (OSError, ValueError, KeyError):
                            pass
                        time.sleep(0.02)
                    end_tree(proc)
                    _, err = proc.communicate(timeout=5)
                    self.assertEqual(proc.returncode, 0, err.decode(errors="replace"))
                    self.assertTrue(out.exists(), f"Popup did not complete: {seen}")
                    self.assertTrue(any(s[0] for s in seen), seen)
                    opened = next((i for i, s in enumerate(seen) if not s[0]), None)
                    self.assertIsNotNone(opened, seen)
                    self.assertFalse(any(s[0] for s in seen[opened:]), seen)
                    self.assertIn((False, 650, 1000, 350), seen, seen)
                    self.assertFalse(own.exists(), "The closed popup kept its reservation")
                finally:
                    end_tree(proc)
                    proc.communicate()
                    end_webviews(tmp)
                    time.sleep(0.5)  # WebView2 children release the temporary profile after the host exits.
            except (AssertionError, subprocess.TimeoutExpired) as failed:  # The log goes away with the folder.
                log = Path(tmp, "claude_ask_popup.log")
                log = log.read_text(encoding="utf-8", errors="replace") if log.exists() else "none"
                raise AssertionError(f"{failed}\nPopup log:\n{log}") from failed

    @unittest.skipIf(os.environ.get("ASK_POPUP_HEADLESS") == "1", "Windows GUI")
    def test_fallback_test_window_records_its_offscreen_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp, "window.place")
            spec = ask_popup.popup_spec(ask_config.default_values(),
                                        {"mode": "text", "text": "A question"}, "test", "#fff")
            spec["_test"] = {"place": str(marker), "workh": 1200,
                             "fallback_eval": (
                                 "$r = [IO.File]::ReadAllText([string]$spec._test.place) | ConvertFrom-Json; "
                                 "$script:result = @{ top = $r.Top; bottom = $r.Bottom; offscreen = $form.Top }; "
                                 "$form.Close()")}
            sp, out = Path(tmp, "spec.json"), Path(tmp, "answer.json")
            sp.write_text(json.dumps(ask_popup.ui_spec(spec)), encoding="utf-8")
            result = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                                     "-WindowStyle", "Hidden", "-File", str(PLACE.with_name("ask_popup_ui.ps1")),
                                     str(sp), str(out)], capture_output=True, timeout=30,
                                    creationflags=0x08000000)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            self.assertTrue(out.exists(), result.stderr.decode(errors="replace"))
            measured = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(measured["bottom"], 1200)
            self.assertEqual(measured["offscreen"], -20000)
            self.assertGreaterEqual(measured["top"], 0)
            self.assertFalse(marker.exists(), "The closed window kept its reservation")


class NoFakeInputTests(unittest.TestCase):
    def test_popup_never_presses_keys_or_mouse(self):
        """A faked key or click lands in whatever app the user is working in."""
        for path in sorted(PLACE.parent.iterdir()):
            if path.suffix not in (".ps1", ".py", ".js", ".html") or path.name.startswith("test_"):
                continue
            with self.subTest(path.name):
                self.assertNotRegex(path.read_text(encoding="utf-8-sig"),
                                    r"(?i)keybd_event|mouse_event|SendInput|SendKeys|SetCursorPos|CGEventPost"
                                    r"|xdotool\W+(key|type|click|mouse)")


if __name__ == "__main__":
    unittest.main()
