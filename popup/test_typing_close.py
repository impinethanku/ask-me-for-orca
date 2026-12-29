"""Regression tests for closing a popup while its answer is being composed."""
import base64
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import ask_config
from test_popup_place import end_tree, end_webviews
import ask_popup
import live
from popup_session import PopupSession


STUB = r'''
param($SpecPath, $OutPath)
$s = [IO.File]::ReadAllText($SpecPath) | ConvertFrom-Json
foreach ($step in $s._plan) {
  Start-Sleep -Milliseconds $step.ms
  if ($step.do -eq "type") { [IO.File]::WriteAllText($s.typing, "1") }
  if ($step.do -eq "late") {
    [IO.File]::WriteAllText($s.typing + ".up", "1")
    while (-not [IO.File]::Exists($s.typing + ".go")) { Start-Sleep -Milliseconds 10 }
    Start-Sleep -Milliseconds 350
    [IO.File]::WriteAllText($s.typing, "1")
  }
  if ($step.do -eq "erase") { [IO.File]::Delete($s.typing) }
  if ($step.do -eq "send") { [IO.File]::WriteAllText($OutPath, '{"answer":"late"}') }
}
'''

def setUpModule():
    """The WebView2 files are no longer in the repository: Orca's plugin downloads them into its app copy.
    Borrow that copy's files so the real window can open here."""
    here = Path(ask_popup.HERE, "wv2")
    installed = Path(os.environ.get("ASK_POPUP_HOME") or Path.home() / ".ask-popup-orca", "app", "wv2")
    if not (here / "WebView2Loader.dll").is_file() and installed.is_dir():
        shutil.copytree(installed, here, dirs_exist_ok=True)


@unittest.skipUnless(os.name == "nt", "Windows hook sessions")
class TypingCloseTests(unittest.TestCase):
    def setUp(self):
        ask_popup.data = {"hook_event_name": "UserPromptSubmit"}
        self.folder = tempfile.TemporaryDirectory(prefix="typing_close_")
        def cleanup():
            for attempt in range(12):
                try:
                    self.folder.cleanup()
                    return
                except OSError:
                    if attempt == 11:
                        raise
                    time.sleep(.5)  # WebView2 may hold its test profile briefly after the window exits.
        self.addCleanup(cleanup)
        self.addCleanup(end_webviews, self.folder.name)  # runs before cleanup: WebView2 first, then the folder
        self.root = Path(self.folder.name)
        self.live_dir = self.root / "live"
        self.live_dir.mkdir()
        for obj, attr, value in (
            (ask_config, "LIVE", self.live_dir),
            (ask_config, "HISTORY", self.root / "history"),
            (ask_popup, "log", lambda *_: None),
            (ask_popup, "board_answer", lambda: None),
            (ask_popup, "board_clear", lambda: None),
            (ask_config, "record_call", lambda *_: None),
            (ask_popup.lifecycle, "inactive", lambda: False),
            (ask_popup, "front_exe", lambda: ""),
            (ask_popup, "idle_sec", lambda: 0),
        ):
            p = patch.object(obj, attr, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(ask_popup, "mode", "stop", create=True)
        p.start()
        self.addCleanup(p.stop)
        # AWAY_SEC 0: the real window measures the PC's real idle time, so a tester away for 3 minutes would close it.
        self.cfg = ask_config.default_values() | {"BOARD_SYNC": False, "ATTACH_DIR": str(self.root), "AWAY_SEC": 0}
        p = patch.object(ask_config, "load", return_value=(self.cfg, None))
        p.start()
        self.addCleanup(p.stop)

    def test_empty_popup_closes_but_typing_latches_until_send(self):
        script = self.root / "stub.ps1"
        script.write_text(STUB, encoding="utf-8")
        for name, plan, keep in (
            ("empty", [("wait", 4000), ("send", 0)], False),
            ("empty_2", [("wait", 4000), ("send", 0)], False),
            ("empty_3", [("wait", 4000), ("send", 0)], False),
            ("typed", [("type", 0), ("send", 1000)], True),
            ("erased_before_close", [("type", 0), ("erase", 800), ("send", 3000)], False),
            ("erased_after_close", [("type", 0), ("erase", 1500), ("send", 400)], True),
        ):
            with self.subTest(name=name):
                sid = "t_" + name
                cancelled_at = []
                killed_at = []
                end_window = subprocess.Popen.kill

                def kill(process):
                    killed_at.append(time.monotonic())
                    end_window(process)

                def close():
                    marker = live.path(sid, "typing")
                    if name.startswith("empty"):
                        time.sleep(1.5)
                    else:
                        until = time.monotonic() + 12
                        while not marker.exists() and time.monotonic() < until:
                            time.sleep(.02)
                        if name == "erased_before_close":
                            while marker.exists() and time.monotonic() < until:
                                time.sleep(.02)
                        else:
                            time.sleep(.1)
                    cancelled_at.append(time.monotonic())
                    PopupSession(sid).cancel()

                steps = [{"do": action, "ms": ms} for action, ms in plan]
                with patch.object(ask_popup, "UI", str(script)), patch.object(ask_popup, "UI_WV", str(script)), \
                     patch.object(ask_popup, "ui_spec", side_effect=lambda spec: spec), \
                     patch.object(subprocess.Popen, "kill", kill):
                    with PopupSession(sid) as session:
                        t = threading.Thread(target=close, daemon=True)
                        t.start()
                        result = ask_popup.run_ui({"mode": "text", "text": "Q?", "wait_sec": 10,
                                                   "attach_dir": str(self.root), "_plan": steps},
                                                  session, live_id=sid)
                        returned_at = time.monotonic()
                        t.join(timeout=2)
                self.assertEqual(bool(result and result.get("answer") == "late"), keep, name)
                self.assertFalse(live.path(sid, "typing").exists(), name)
                if name.startswith("empty"):
                    # Up to the moment the popup is ended: how long Windows then takes to remove the process
                    # depends on how busy the PC is.
                    self.assertEqual(len(killed_at), 1, name)
                    self.assertLess(killed_at[0] - cancelled_at[0], 1.0)
                    # The hook must not hang after that either. The window would close by itself after 4 seconds.
                    self.assertLess(returned_at - cancelled_at[0], 2.5)

    def test_dead_popup_marker_does_not_protect_new_popup(self):
        sid = "stale"
        live.path(sid, "typing").write_text("1", encoding="utf-8")
        script = self.root / "stub.ps1"
        script.write_text(STUB, encoding="utf-8")
        with patch.object(ask_popup, "UI", str(script)), patch.object(ask_popup, "UI_WV", str(script)), \
             patch.object(ask_popup, "ui_spec", side_effect=lambda spec: spec):
            with PopupSession(sid) as session:
                self.assertFalse(live.path(sid, "typing").exists())
                def close():
                    time.sleep(1.5)
                    PopupSession(sid).cancel()
                t = threading.Thread(target=close, daemon=True)
                t.start()
                got = ask_popup.run_ui({"mode": "text", "text": "Q?", "wait_sec": 10,
                                        "_plan": [{"do": "wait", "ms": 4000}, {"do": "send", "ms": 0}]},
                                       session, live_id=sid)
                t.join(timeout=2)
        self.assertIsNone(got)
        self.assertFalse(live.path(sid, "typing").exists())

    def test_close_signals_without_deleting_live_record(self):
        sid = "manual"
        ask_popup.mode = "close"
        live.put(sid, {"mode": "text", "text": "Question?"}, "Agent")
        with PopupSession(sid) as session:
            live.path(sid, "typing").write_text("1", encoding="utf-8")
            self.assertEqual(ask_popup.handle(sid), 0)
            self.assertTrue(session.cancelled())
            self.assertTrue(live.path(sid, "json").exists())
            self.assertTrue(live.path(sid, "typing").exists())
            live.path(sid, "typing").unlink()
            self.assertEqual(ask_popup.handle(sid), 0)
            self.assertTrue(session.cancelled())
            self.assertTrue(live.path(sid, "json").exists())

    def test_first_letter_marker_after_close_signal_is_kept(self):
        sid = "first_letter"
        script = self.root / "stub.ps1"
        script.write_text(STUB, encoding="utf-8")
        marker = live.path(sid, "typing")
        live.put(sid, {"mode": "text", "text": "Question?"}, "Agent")
        reached = []

        def close():
            until = time.monotonic() + 12
            while not Path(str(marker) + ".up").exists() and time.monotonic() < until:
                time.sleep(.02)
            if not Path(str(marker) + ".up").exists():
                return
            ask_popup.mode = "close"
            ask_popup.handle(sid)
            reached.append(not marker.exists() and live.path(sid, "json").exists())
            Path(str(marker) + ".go").write_text("1", encoding="utf-8")

        with patch.object(ask_popup, "UI", str(script)), patch.object(ask_popup, "UI_WV", str(script)), \
             patch.object(ask_popup, "ui_spec", side_effect=lambda spec: spec):
            with PopupSession(sid) as session:
                t = threading.Thread(target=close, daemon=True)
                t.start()
                result = ask_popup.run_ui({"mode": "text", "text": "Q?", "wait_sec": 10,
                                           "_plan": [{"do": "late", "ms": 0}, {"do": "send", "ms": 1000}]},
                                          session, live_id=sid)
                t.join(timeout=2)
        self.assertEqual(reached, [True])
        self.assertEqual(result.get("answer") if result else None, "late")
        self.assertFalse(marker.exists())

    def test_close_clears_the_record_when_no_popup_is_running(self):
        sid = "crashed"
        ask_popup.mode = "close"
        live.put(sid, {"mode": "text", "text": "Question?"}, "Agent")
        live.path(sid, "typing").write_text("1", encoding="utf-8")
        self.assertEqual(ask_popup.handle(sid), 0)
        self.assertEqual(list(live.path(sid, "json").parent.glob(sid + ".*")), [])

    def test_done_and_close_in_both_orders_keep_typed_answer(self):
        script = self.root / "stub.ps1"
        script.write_text(STUB, encoding="utf-8")
        other = live.path("other_session", "hold")
        other.write_text("1", encoding="utf-8")
        for first in ("done", "close"):
            for gap in (0, .3, .6):
                with self.subTest(first=first, gap=gap):
                    sid = f"race_{first}_{int(gap * 1000)}"
                    live.put(sid, {"mode": "text", "text": "Question?"}, "Agent")
                    observations = []

                    def signal():
                        marker = live.path(sid, "typing")
                        until = time.monotonic() + 10
                        while not marker.exists() and time.monotonic() < until:
                            time.sleep(.02)
                        for event in (first, "close" if first == "done" else "done"):
                            ask_popup.mode = event
                            ask_popup.handle(sid)
                            observations.append(marker.exists() and live.path(sid, "json").exists() and other.exists())
                            time.sleep(gap)

                    with patch.object(ask_popup, "UI", str(script)), \
                         patch.object(ask_popup, "UI_WV", str(script)), \
                         patch.object(ask_popup, "ui_spec", side_effect=lambda spec: spec):
                        with PopupSession(sid) as session:
                            t = threading.Thread(target=signal, daemon=True)
                            t.start()
                            got = ask_popup.run_ui({"mode": "text", "text": "Q?", "wait_sec": 10,
                                                    "attach_dir": str(self.root),
                                                    "_plan": [{"do": "type", "ms": 0}, {"do": "send", "ms": 1300}]},
                                                   session, live_id=sid)
                            t.join(timeout=3)
                    self.assertEqual(observations, [True, True])
                    self.assertEqual(got.get("answer") if got else None, "late")
                    self.assertTrue(other.exists())
                    live.remove(sid)

    @unittest.skipIf(os.environ.get("ASK_POPUP_HEADLESS") == "1", "Windows GUI")
    def test_board_answer_saves_draft_with_selection_photo_and_history(self):
        image = self.root / "board.png"
        image.write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL/nwAAAABJRU5ErkJggg=="))
        image_data = "data:image/png;base64," + base64.b64encode(image.read_bytes()).decode()
        for ui in ("fallback", "webview"):
            for filled in (True, False):
                with self.subTest(ui=ui, filled=filled):
                    sid = f"board_{ui}_{filled}"
                    marker = live.path(sid, "typing")
                    if filled:
                        script = ("$items[0][1][0].Checked=$true; $items[0][2].Text='board note'; "
                                  f"[void](Add-Files @('{image}'))") if ui == "fallback" else (
                                  "items[0].inputs[0].checked=true; items[0].memo.value='board note'; "
                                  f"addImage('{image_data}'); changed(true);")
                    else:
                        script = ""
                    spec = {"mode": "questions", "questions": [{"question": "Pick?", "header": "Choice",
                            "multiSelect": False, "options": [{"label": "A"}]}],
                            "_test": {"eval": script, "userDataFolder": str(self.root / (sid + "_profile"))}}
                    start = time.monotonic()
                    answers = []

                    def board():
                        if (filled and not marker.exists()) or (not filled and time.monotonic() - start < 3):
                            return None
                        answers.append("board")
                        return {"answer": "from board"}

                    before = set((self.root / "history").glob("*.json"))
                    drafts_before = set(self.root.glob("draft_*.txt"))
                    with patch.object(ask_popup, "config", self.cfg, create=True), \
                         patch.object(ask_popup, "data", {"session_id": sid, "cwd": str(self.root)}), \
                         patch.object(ask_popup, "board_answer", side_effect=board), \
                         patch.object(ask_popup, "UI_WV", ask_popup.UI_WV if ui == "webview" else str(self.root / "missing.ps1")):
                        with PopupSession(sid) as session:
                            got = ask_popup.show(spec, session)
                    self.assertEqual(got["answer"], "from board")
                    self.assertTrue(got["_board"])
                    self.assertEqual(answers, ["board"])
                    entries = set((self.root / "history").glob("*.json")) - before
                    self.assertEqual(len(entries), 1)
                    record = json.loads(entries.pop().read_text(encoding="utf-8"))
                    self.assertEqual(record["draft"], got.get("draft", ""))
                    if filled:
                        path = Path(record["draft"])
                        self.assertTrue(path.is_file(), got)
                        content = path.read_text(encoding="utf-8-sig")
                        self.assertIn("board note", content)
                        self.assertIn("A", content)
                        self.assertIn(".png", content)
                    else:
                        self.assertEqual(record["draft"], "")
                        self.assertEqual(set(self.root.glob("draft_*.txt")), drafts_before)

    @unittest.skipIf(os.environ.get("ASK_POPUP_HEADLESS") == "1", "Windows GUI")
    def test_a_page_too_long_for_navigate_to_string_opens(self):
        # More than WebView2's NavigateToString takes: big pictures, or fewer characters of Korean.
        (self.root / "big.png").write_bytes(os.urandom(2_000_000))
        for name, page in (("picture", '<img src="big.png">'), ("korean", "<p>" + "가" * 600_000)):
            with self.subTest(page=name):
                (self.root / "v.html").write_text(page, encoding="utf-8")
                spec = {"mode": "text", "text": 'Use it?\n\n::orca-visual{file="v.html"}',
                        "_test": {"send": True, "answer": "shown", "userDataFolder": str(self.root / name)}}
                with patch.object(ask_popup, "config", self.cfg, create=True), \
                     patch.object(ask_popup, "data", {"session_id": name, "cwd": str(self.root)}), \
                     patch.dict(os.environ, {"ORCA_CHAT_SCRATCH_DIR": str(self.root)}), \
                     patch.object(ask_popup, "UI", str(self.root / "missing.ps1")):  # No fallback window.
                    with PopupSession(name) as session:
                        self.assertEqual(ask_popup.show(spec, session)["answer"], "shown")

    @unittest.skipIf(os.environ.get("ASK_POPUP_HEADLESS") == "1", "Windows GUI")
    def test_board_answer_waits_for_busy_window_to_save_draft(self):
        sid = "busy_board"
        blocked = self.root / "ui_blocked.txt"
        marker = live.path(sid, "typing")
        script = ("$box.Text='valuable unsent text'; "
                  "$script:blockTimer=New-Object System.Windows.Forms.Timer; "
                  "$script:blockTimer.Interval=450; "
                  "$script:blockTimer.Add_Tick({ $script:blockTimer.Stop(); "
                  f"[IO.File]::WriteAllText('{blocked}', '1'); "
                  "Start-Sleep -Milliseconds 4000 }); $script:blockTimer.Start()")
        spec = {"mode": "text", "text": "Question?", "_test": {"eval": script}}
        answers = []

        def board():
            if not blocked.exists():
                return None
            self.assertTrue(marker.exists(), "The real typing timer must have fired before blocking")
            answers.append("board")
            return {"answer": "from board"}

        with patch.object(ask_popup, "config", self.cfg, create=True), \
             patch.object(ask_popup, "data", {"session_id": sid, "cwd": str(self.root)}), \
             patch.object(ask_popup, "board_answer", side_effect=board), \
             patch.object(ask_popup, "UI_WV", str(self.root / "missing.ps1")):
            with PopupSession(sid) as session:
                got = ask_popup.show(spec, session)
        self.assertTrue(blocked.exists(), "The UI event handler did not block")
        self.assertEqual(answers, ["board"])
        self.assertEqual(got["answer"], "from board")
        self.assertTrue(got["_board"])
        entries = list((self.root / "history").glob("*.json"))
        self.assertEqual(len(entries), 1)
        entry = json.loads(entries[0].read_text(encoding="utf-8"))
        self.assertEqual(entry["draft"], got.get("draft"))
        self.assertIn("valuable unsent text", Path(entry["draft"]).read_text(encoding="utf-8-sig"))

    @unittest.skipIf(os.environ.get("ASK_POPUP_HEADLESS") == "1", "Windows GUI")
    def test_hook_exit_connects_draft_to_single_history_entry(self):
        for ui in ("fallback", "webview"):
            with self.subTest(ui=ui):
                sid = "gone_" + ui
                script = "$box.Text='keep after exit'" if ui == "fallback" else (
                    "ta.value='keep after exit'; changed(false);")
                spec = {"mode": "text", "text": "Question?",
                        "_test": {"eval": script, "userDataFolder": str(self.root / (sid + "_profile"))}}
                before = set((self.root / "history").glob("*.json"))
                released = []

                def end_hook(session):
                    until = time.monotonic() + 12
                    while not live.path(sid, "typing").exists() and time.monotonic() < until:
                        time.sleep(.02)
                    if live.path(sid, "typing").exists():
                        session.api.CloseHandle(session.lifetime_handle)
                        session.lifetime_handle = None
                        released.append(True)

                with patch.object(ask_popup, "config", self.cfg, create=True), \
                     patch.object(ask_popup, "data", {"session_id": sid, "cwd": str(self.root)}), \
                     patch.object(ask_popup, "UI_WV", ask_popup.UI_WV if ui == "webview" else str(self.root / "missing.ps1")):
                    with PopupSession(sid) as session:
                        t = threading.Thread(target=end_hook, args=(session,), daemon=True)
                        t.start()
                        got = ask_popup.show(spec, session)
                        t.join(timeout=3)
                self.assertEqual(released, [True])
                entries = set((self.root / "history").glob("*.json")) - before
                self.assertEqual(len(entries), 1)
                entry = json.loads(entries.pop().read_text(encoding="utf-8"))
                self.assertEqual(entry["draft"], got["draft"])
                self.assertIn("keep after exit", Path(entry["draft"]).read_text(encoding="utf-8-sig"))

    def test_cancelled_board_answer_keeps_its_popup_draft(self):
        sid = "cancelled_board"
        draft = self.root / "draft_preserved.txt"
        draft.write_text("the unfinished popup answer", encoding="utf-8")

        def replied(spec, session=None, live_id=None):
            session.cancel()
            return {"answer": "sent from board", "_board": True, "draft": str(draft)}

        with patch.object(ask_popup, "config", self.cfg, create=True), \
             patch.object(ask_popup, "data", {"session_id": sid, "cwd": str(self.root)}), \
             patch.object(ask_popup, "run_ui", side_effect=replied):
            with PopupSession(sid) as session:
                got = ask_popup.show({"mode": "text", "text": "Question?"}, session)
        entries = list((self.root / "history").glob("*.json"))
        self.assertEqual(len(entries), 1)
        self.assertEqual(got["draft"], str(draft))
        self.assertEqual(json.loads(entries[0].read_text(encoding="utf-8"))["draft"], str(draft))
        self.assertEqual(list(self.root.glob("draft_*.txt")), [draft])

    def test_late_answer_survives_hook_cancel_for_all_modes(self):
        q = {"question": "Which?", "options": [{"label": "A"}]}
        for mode, answer, given in (
            ("stop", {"answer": "late response"}, {"last_assistant_message": "What should I do?"}),
            ("pre", {"answers": {"Which?": "A"}}, {"tool_name": "AskUserQuestion", "tool_input": {"questions": [q]}}),
            ("ask", {"answers": {"0": "A"}}, {"questions": [q], "reply": True, "agent": "Codex"}),
        ):
            with self.subTest(mode=mode):
                sid = "late_" + mode
                input_data = {"session_id": sid, "cwd": "", **given}
                def fake_ui(spec, session=None, live_id=None):
                    self.assertIsNotNone(session)
                    session.cancel()
                    return answer
                out, err = io.StringIO(), io.StringIO()
                with patch.object(ask_popup, "run_ui", side_effect=fake_ui), \
                     patch.object(sys, "argv", ["ask_popup.py", mode]), \
                     patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(input_data).encode()))), \
                     redirect_stdout(out), redirect_stderr(err):
                    code = ask_popup.main()
                if mode == "stop":
                    self.assertEqual(code, 2)
                    self.assertIn("late response", err.getvalue())
                else:
                    self.assertEqual(code, 0)
                    parsed = json.loads(out.getvalue())
                    if mode == "pre":
                        self.assertEqual(parsed["hookSpecificOutput"]["updatedInput"]["answers"], answer["answers"])
                    else:
                        self.assertEqual(parsed["answers"], [["A"]])
                saved = list(self.root.glob("draft_*.txt"))
                self.assertTrue(any(("late response" if mode == "stop" else "A") in f.read_text(encoding="utf-8-sig")
                                    for f in saved), mode)
                for f in saved:
                    f.unlink()

    @unittest.skipIf(os.environ.get("ASK_POPUP_HEADLESS") == "1", "Windows GUI")
    def test_real_ui_scripts_create_and_clear_typing_marker(self):
        image = self.root / "test.png"
        image.write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL/nwAAAABJRU5ErkJggg=="))
        for ui in ("ask_popup_ui.ps1", "ask_popup_wv.ps1"):
            for kind in ("text", "choice", "image"):
                with self.subTest(ui=ui, kind=kind):
                    marker = self.root / f"{ui}_{kind}.typing"
                    output = self.root / f"{ui}_{kind}.json"
                    if ui == "ask_popup_ui.ps1":
                        if kind == "text":
                            start, clear = "$script:inp = $box; $script:inp.Text = 'draft'", "$script:inp.Text = ''"
                        elif kind == "choice":
                            start = "$script:inp = $items[0][1][0]; $script:inp.Checked = $true"
                            clear = "$script:inp.Checked = $false"
                        else:
                            start = f"[void](Add-Files @('{str(image).replace(chr(39), chr(39)*2)}'))"
                            clear = "($att.Controls[0].Controls | Where-Object { $_ -is [System.Windows.Forms.Button] } | Select-Object -First 1).PerformClick()"
                        script = (start + "; $script:erase = New-Object System.Windows.Forms.Timer; "
                                  "$script:erase.Interval = 1000; "
                                  "$script:erase.Add_Tick({ $script:erase.Stop(); " + clear + " }); "
                                  "$script:erase.Start(); $script:finish = New-Object System.Windows.Forms.Timer; "
                                  "$script:finish.Interval = 2100; "
                                  "$script:finish.Add_Tick({ $script:finish.Stop(); $form.Close() }); "
                                  "$script:finish.Start()")
                    else:
                        if kind == "text":
                            start = "ta.value = 'draft'; ta.dispatchEvent(new Event('input', {bubbles:true}));"
                            clear = "ta.value = ''; ta.dispatchEvent(new Event('input', {bubbles:true}));"
                        elif kind == "choice":
                            start = "items[0].inputs[0].checked = true; items[0].inputs[0].dispatchEvent(new Event('change', {bubbles:true}));"
                            clear = "items[0].inputs[0].checked = false; items[0].inputs[0].dispatchEvent(new Event('change', {bubbles:true}));"
                        else:
                            start = f"addImage('data:image/png;base64,{base64.b64encode(image.read_bytes()).decode()}');"
                            clear = "document.querySelector('#atts .att button').click();"
                        script = (start + "setTimeout(function(){" + clear + "}, 1000); "
                                  "setTimeout(function(){post({type:'close'});}, 2200);")
                    spec = {
                        "mode": "questions" if kind == "choice" else "text", "title": "Offscreen typing test",
                        "text": "Question?", "who": "Test", "color": "#ffd23f", "language": "ko",
                        "labels": ask_config.LABELS["ko"], "wait_sec": 15, "away_sec": 0,
                        "focus_app": "", "attach_dir": str(self.root), "typing": str(marker),
                        "_test": {"eval": script},
                    }
                    if kind == "choice":
                        spec["questions"] = [{"question": "Pick?", "header": "Choice", "multiSelect": False,
                                              "options": [{"label": "A", "description": "Option A"}]}]
                    spec = ask_popup.ui_spec(spec)
                    spec_path = self.root / f"{ui}_{kind}_spec.json"
                    spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
                    path = Path(ask_popup.HERE) / ui
                    with subprocess.Popen(
                        ["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                         "-WindowStyle", "Hidden", "-File", str(path), str(spec_path), str(output)],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=ask_popup.NO_WINDOW,
                    ) as process:
                        seen = []
                        until = time.monotonic() + 18
                        while process.poll() is None and time.monotonic() < until:
                            exists = marker.exists()
                            if not seen or seen[-1] != exists:
                                seen.append(exists)
                            time.sleep(.025)
                        end_tree(process)
                        stdout, stderr = process.communicate(timeout=5)
                    detail = f"{ui}/{kind}: states={seen}, exit={process.returncode}, stderr={stderr[-400:]!r}, stdout={stdout[-200:]!r}"
                    self.assertEqual(process.returncode, 0, detail)
                    self.assertEqual(seen, [False, True, False], detail)

    @unittest.skipIf(os.environ.get("ASK_POPUP_HEADLESS") == "1", "Windows GUI")
    def test_renderer_crash_restores_text_choices_and_images(self):
        image = self.root / "restore.png"
        image.write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL/nwAAAABJRU5ErkJggg=="))
        data_url = "data:image/png;base64," + base64.b64encode(image.read_bytes()).decode()
        cases = (
            ("text", "ta.value='half written'; ta.dispatchEvent(new Event('input', {bubbles:true}));"),
            ("choices", "items[0].inputs[0].checked=true; items[0].inputs[1].checked=true; "
                        "items[0].memo.value='note A'; items[1].inputs[1].checked=true; "
                        "items[1].memo.value='note B'; changed(false);"),
            ("choices_plain", "items[0].inputs[0].checked=true; items[0].inputs[1].checked=true; "
                              "items[1].inputs[1].checked=true; changed(false);"),
            ("image", "addImage('" + data_url + "');"),
        )
        for kind, script in cases:
            with self.subTest(kind=kind):
                report = self.root / (kind + "_restored.json")
                trace = self.root / (kind + "_send.txt")
                marker = live.path(kind, "typing")
                fallback = (
                    "$state = @{text=[string]$box.Text; "
                    "picked=@(); memos=@(); "
                    "images=@($script:atts); typing=[IO.File]::Exists([string]$spec.typing)}; "
                    "if ($items) { $state.picked=@($items | ForEach-Object { @($_[1] | Where-Object { $_.Checked } | ForEach-Object { $_.Text }) -join ',' }); "
                    "$state.memos=@($items | ForEach-Object { $_[2].Text }) }; "
                    "[IO.File]::WriteAllText([string]$spec._test.report, ($state | ConvertTo-Json -Depth 6)); "
                    "[IO.File]::AppendAllText([string]$spec._test.trace, 'send' + [Environment]::NewLine); "
                    "& $doSend"
                )
                spec = {
                    "mode": "questions" if kind.startswith("choices") else "text",
                    "text": "Question?", "title": "Offscreen crash test", "who": "Test",
                    "color": "#ffd23f", "language": "ko", "labels": ask_config.LABELS["ko"],
                    "wait_sec": 20, "away_sec": 0, "attach_dir": str(self.root),
                    "focus_app": "",
                    "_test": {"eval": script, "crash": True, "report": str(report), "trace": str(trace),
                              "fallback_eval": fallback, "userDataFolder": str(self.root / (kind + "_profile"))},
                }
                if kind.startswith("choices"):
                    spec["questions"] = [
                        {"question": "Pick A?", "header": "A", "multiSelect": True,
                         "options": [{"label": "one"}, {"label": "two"}]},
                        {"question": "Pick B?", "header": "B", "multiSelect": False,
                         "options": [{"label": "yes"}, {"label": "no"}]},
                    ]
                plain = kind == "choices_plain"
                if plain:  # Another agent's questions: answers come by position, so equal texts stay apart.
                    spec["indexed"] = True
                    spec["questions"][1]["question"] = "Pick A?"
                a, b = ("0", "1") if plain else ("Pick A?", "Pick B?")
                with PopupSession(kind) as session:
                    answer = ask_popup.run_ui(spec, session, live_id=kind)
                self.assertTrue(report.exists(), "WebView did not reach the restored fallback")
                self.assertEqual(trace.read_text(encoding="utf-8").splitlines(), ["send"])
                state = json.loads(report.read_text(encoding="utf-8-sig"))
                self.assertTrue(state["typing"], state)
                self.assertFalse(marker.exists())
                if kind == "text":
                    self.assertEqual(state["text"], "half written")
                    self.assertEqual(answer.get("answer"), "half written")
                elif kind.startswith("choices"):
                    self.assertEqual(state["picked"], ["one,two", "no"])
                    self.assertEqual(state["memos"], ["note A", "note B"] if kind == "choices" else ["", ""])
                    self.assertEqual(answer["picked"][a], ["one", "two"])
                    self.assertIn("one, two", answer["answers"][a])
                    if kind == "choices":
                        self.assertIn("note B", answer["answers"][b])
                    else:
                        out = io.StringIO()
                        with patch.object(ask_popup, "data", {"questions": spec["questions"], "reply": True}, create=True), \
                             patch.object(ask_popup, "show", return_value=answer), \
                             patch.object(ask_popup, "skip_words", return_value=False), redirect_stdout(out):
                            self.assertEqual(ask_popup.ask_for_agent(None), 0)
                        self.assertEqual(json.loads(out.getvalue()), {"answers": [["one", "two"], ["no"]]})
                else:
                    self.assertEqual(len(state["images"]), 1)
                    self.assertTrue(Path(state["images"][0]).is_file())
                    self.assertIn(state["images"][0], answer["answer"])
                self.assertTrue(list(self.root.glob("draft_*.txt")), "No draft saved after renderer failure")
                for draft in self.root.glob("draft_*.txt"):
                    draft.unlink()


if __name__ == "__main__":
    unittest.main()
