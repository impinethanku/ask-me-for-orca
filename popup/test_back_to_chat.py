"""The popup closes by itself when the user goes back to Orca and opens the chat that asked.

Orca's record of its open tabs is made up here in the same form as Orca writes it (see orca_tab.py)."""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import ask_config
import ask_popup
import lifecycle
import live
import orca_tab
import plugin_bridge

BOT = "folder:5b1c0f3e-0000-4000-8000-000000000001"
REPO = "6d2a9e41-0000-4000-8000-000000000002::C:/work/repo"


def key(*parts):
    return json.dumps(list(parts), separators=(",", ":"))


def tab(chat):
    return {"id": orca_tab.TAB + chat, "entityId": chat, "contentType": "agent-session"}


def make_record(folder, open_chat="chat-a", workspace=BOT, profile="default", parts=None, wal=False):
    """profiles/<profile>/profile-state.db with workspace shown and open_chat as its open tab. Another chat of the
    same workspace and a repository workspace (whose open tab is also open_chat) are in it too."""
    db = Path(folder, "profiles", profile, "profile-state.db")
    db.parent.mkdir(parents=True, exist_ok=True)
    other = REPO if workspace == BOT else BOT
    rows = {
        key("activeWorktreeId"): workspace,
        key("activeWorkspaceKey"): workspace,
        key("activeGroupIdByWorktree", workspace): "group-1",
        key("tabGroups", workspace): [{"id": "group-1", "activeTabId": orca_tab.TAB + open_chat},
                                      {"id": "group-2", "activeTabId": orca_tab.TAB + "chat-in-group-2"}],
        key("unifiedTabs", workspace): [*map(tab, dict.fromkeys([open_chat, "chat-b", "chat-in-group-2"])),
                                        {"id": "terminal-1", "entityId": "pty-1", "contentType": "terminal"}],
        key("activeGroupIdByWorktree", other): "group-9",
        key("tabGroups", other): [{"id": "group-9", "activeTabId": orca_tab.TAB + "chat-elsewhere"}],
        key("unifiedTabs", other): [tab("chat-elsewhere")],
    }
    rows.update(parts or {})
    connection = sqlite3.connect(db)
    try:
        if wal:
            connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE IF NOT EXISTS profile_state_document_parts "
                           "(domain TEXT NOT NULL, part_key TEXT NOT NULL, payload TEXT, PRIMARY KEY (domain, part_key))")
        connection.execute("DELETE FROM profile_state_document_parts")
        connection.executemany("INSERT INTO profile_state_document_parts VALUES ('workspaceSession', ?, ?)",
                               [(k, None if v is None else json.dumps(v)) for k, v in rows.items()])
        # The older table keeps a stale copy; it must never count.
        connection.execute("CREATE TABLE IF NOT EXISTS profile_state_documents (domain TEXT PRIMARY KEY, payload TEXT)")
        connection.execute("INSERT OR REPLACE INTO profile_state_documents VALUES ('workspaceSession', ?)",
                           (json.dumps({"activeWorktreeId": BOT, "activeTabId": orca_tab.TAB + "stale-chat"}),))
        connection.commit()
    finally:
        connection.close()
    return db


class RecordTests(unittest.TestCase):
    """Reading the open tab from Orca's record."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="orca_tab_"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def test_the_open_chat_is_the_one_that_asked(self):
        make_record(self.folder, "chat-a")
        self.assertTrue(orca_tab.showing("chat-a", self.folder))
        self.assertTrue(orca_tab.showing("orca_session_id:chat-a", self.folder))  # As Orca's CLI names it.

    def test_another_chat_or_workspace_is_not(self):
        make_record(self.folder, "chat-a")
        self.assertFalse(orca_tab.showing("chat-b", self.folder))  # Same bot, another chat.
        self.assertFalse(orca_tab.showing("chat-in-group-2", self.folder))  # Open in a group not in use.
        self.assertFalse(orca_tab.showing("chat-elsewhere", self.folder))  # Open in a workspace not shown.
        self.assertFalse(orca_tab.showing("stale-chat", self.folder))  # Only the older table names it.
        make_record(self.folder, "chat-a", workspace=REPO)
        self.assertTrue(orca_tab.showing("chat-a", self.folder))
        self.assertFalse(orca_tab.showing("chat-elsewhere", self.folder))

    def test_no_chat_or_a_group_room_never_matches(self):
        make_record(self.folder, "bot-group-member-1")
        for chat in ("", None, "bot-group-member-1", "orca_session_id:"):
            with self.subTest(chat=chat):
                self.assertFalse(orca_tab.showing(chat, self.folder))

    def test_missing_or_changed_record_is_not_known(self):
        self.assertFalse(orca_tab.showing("chat-a", self.folder))  # No record at all.
        self.assertIsNone(orca_tab.state_db(self.folder / "nowhere"))
        db = make_record(self.folder, "chat-a")
        cases = {
            "workspaces disagree": {key("activeWorkspaceKey"): REPO},
            "no workspace": {key("activeWorktreeId"): None, key("activeWorkspaceKey"): None},
            "no group": {key("activeGroupIdByWorktree", BOT): None},
            "groups not a list": {key("tabGroups", BOT): {"group-1": orca_tab.TAB + "chat-a"}},
            "tab is not a chat": {key("tabGroups", BOT): [{"id": "group-1", "activeTabId": "terminal-1"}]},
            "tab list says another chat": {key("unifiedTabs", BOT): [{**tab("chat-a"), "entityId": "chat-b"}]},
            "tab list says not a chat": {key("unifiedTabs", BOT): [{**tab("chat-a"), "contentType": "editor"}]},
            "tab missing from tab list": {key("unifiedTabs", BOT): [tab("chat-b")]},
        }
        for name, parts in cases.items():
            with self.subTest(name):
                make_record(self.folder, "chat-a", parts=parts)
                self.assertFalse(orca_tab.showing("chat-a", self.folder))
        with self.subTest("payload is not JSON"):
            make_record(self.folder, "chat-a")
            with sqlite3.connect(db) as connection:
                connection.execute("UPDATE profile_state_document_parts SET payload = '{oops' WHERE part_key = ?",
                                   (key("tabGroups", BOT),))
            connection.close()
            self.assertFalse(orca_tab.showing("chat-a", self.folder))
        with self.subTest("no such table"):
            with sqlite3.connect(db) as connection:
                connection.execute("DROP TABLE profile_state_document_parts")
            connection.close()
            self.assertFalse(orca_tab.showing("chat-a", self.folder))
        with self.subTest("not a database"):
            db.write_bytes(b"not sqlite at all" * 100)
            self.assertFalse(orca_tab.showing("chat-a", self.folder))

    def test_any_shape_of_value_is_not_known(self):
        cases = {
            "worktree is an object": {key("activeWorktreeId"): {"id": "x"}},
            "workspace key is a list": {key("activeWorkspaceKey"): ["x"]},
            "one is an object, the other not written": {key("activeWorktreeId"): {"id": BOT}, key("activeWorkspaceKey"): None},
            "one is a number": {key("activeWorkspaceKey"): 7},
        }
        for name, parts in cases.items():
            with self.subTest(name):
                db = make_record(self.folder, "chat-a", parts=parts)
                self.assertEqual(orca_tab.open_chat(db), "")
                self.assertFalse(orca_tab.showing("chat-a", self.folder))
        with self.subTest("nested too deep to read"):
            db = make_record(self.folder, "chat-a")
            with sqlite3.connect(db) as connection:
                connection.execute("UPDATE profile_state_document_parts SET payload = ? WHERE part_key = ?",
                                   ("[" * 100000, key("tabGroups", BOT)))
                connection.execute("INSERT INTO profile_state_document_parts VALUES ('workspaceSession', ?, '1')",
                                   ("[" * 100000,))
            connection.close()
            self.assertEqual(orca_tab.open_chat(db), "")
        with self.subTest("a key that is not text"):
            db = make_record(self.folder, "chat-a")
            with sqlite3.connect(db) as connection:
                connection.execute("INSERT INTO profile_state_document_parts VALUES ('workspaceSession', ?, '1')", (b"\xff",))
            connection.close()
            self.assertEqual(orca_tab.open_chat(db), "chat-a")

    def test_a_folder_that_cannot_be_a_path_is_not_known(self):
        self.assertIsNone(orca_tab.state_db("bad\0folder"))
        self.assertFalse(orca_tab.showing("chat-a", "bad\0folder"))
        env = {k: v for k, v in os.environ.items() if k != "ORCA_USER_DATA_PATH"}
        with patch.dict(os.environ, env, clear=True), \
                patch.object(lifecycle, "read_alive", return_value={"profile": "bad\0folder"}):  # The worker's own file.
            self.assertFalse(orca_tab.showing("chat-a"))

    def test_the_profile_written_last_is_the_one_in_use(self):
        old = make_record(self.folder, "chat-a", profile="work")
        new = make_record(self.folder, "chat-b", profile="home")
        os.utime(old, (time.time() - 60, time.time() - 60))
        self.assertEqual(orca_tab.state_db(self.folder), new)
        self.assertTrue(orca_tab.showing("chat-b", self.folder))
        self.assertFalse(orca_tab.showing("chat-a", self.folder))

    def test_reading_leaves_orca_free_to_write(self):
        db = make_record(self.folder, "chat-a", wal=True)
        orca = sqlite3.connect(db, timeout=0, isolation_level=None)  # Orca keeps its file open in WAL mode.
        try:
            for _ in range(3):
                self.assertTrue(orca_tab.showing("chat-a", self.folder))
                orca.execute("BEGIN IMMEDIATE")  # Would fail at once if the read had left a lock behind.
                orca.execute("UPDATE profile_state_document_parts SET payload = payload WHERE part_key = ?",
                             (key("activeWorktreeId"),))
                orca.execute("COMMIT")
        finally:
            orca.close()
        make_record(self.folder, "chat-a")
        self.assertTrue(orca_tab.showing("chat-a", self.folder))
        exclusive = sqlite3.connect(db, timeout=0, isolation_level=None)
        try:
            exclusive.execute("BEGIN EXCLUSIVE")
            exclusive.execute("ROLLBACK")
        finally:
            exclusive.close()

    def test_data_folder_is_the_workers(self):
        with patch.dict(os.environ, {"ORCA_USER_DATA_PATH": str(self.folder)}):
            self.assertEqual(orca_tab.data_folder(), self.folder)
        env = {k: v for k, v in os.environ.items() if k != "ORCA_USER_DATA_PATH"}
        with patch.dict(os.environ, env, clear=True), \
                patch.object(lifecycle, "read_alive", return_value={"profile": str(self.folder / "w")}):
            self.assertEqual(orca_tab.data_folder(), self.folder / "w")
        with patch.dict(os.environ, {**env, "APPDATA": str(self.folder / "roaming"), "XDG_CONFIG_HOME": str(self.folder / "xdg")},
                        clear=True), patch.object(lifecycle, "read_alive", return_value={}):
            for platform, expected in (("win32", self.folder / "roaming" / "orca"), ("linux", self.folder / "xdg" / "orca"),
                                       ("darwin", Path.home() / "Library" / "Application Support" / "orca")):
                with self.subTest(platform=platform), patch.object(orca_tab.sys, "platform", platform):
                    self.assertEqual(orca_tab.data_folder(), expected)


class WatchTests(unittest.TestCase):
    """How long the chat has to stay open, and how often the front window is asked."""

    def setUp(self):
        self.open = True
        self.front = True
        self.asked = 0
        p = patch.object(orca_tab, "showing", lambda chat, folder=None: self.open and chat == "chat-a")
        p.start()
        self.addCleanup(p.stop)

    def in_front(self):
        self.asked += 1
        return self.front

    def test_passing_through_does_not_close(self):
        watch = orca_tab.Watch("chat-a", self.in_front)
        self.assertFalse(watch.back(0.0))
        self.assertFalse(watch.back(0.3))
        self.open = False  # Gone on to another chat.
        self.assertFalse(watch.back(0.6))
        self.open = True
        self.assertFalse(watch.back(0.9))
        self.assertFalse(watch.back(1.2))
        self.assertTrue(watch.back(1.2 + orca_tab.DWELL_SEC))

    def test_closes_within_a_second_of_staying(self):
        watch = orca_tab.Watch("chat-a", self.in_front)
        now, closed = 0.0, None
        while closed is None and now < 5:
            if watch.back(now):
                closed = now
            now = round(now + 0.1, 3)  # run_ui's loop.
        self.assertIsNotNone(closed)
        self.assertGreaterEqual(closed, orca_tab.DWELL_SEC)
        self.assertLessEqual(closed, orca_tab.DWELL_SEC + orca_tab.CHECK_SEC + 0.1)

    def test_orca_behind_does_not_close_and_is_asked_less_often(self):
        self.front = False
        watch = orca_tab.Watch("chat-a", self.in_front)
        for step in range(30):  # Three seconds of run_ui's loop.
            self.assertFalse(watch.back(step / 10))
        self.assertLessEqual(self.asked, 3 / orca_tab.BEHIND_SEC + 1)

    def test_front_window_is_asked_only_while_the_chat_is_open(self):
        self.open = False
        watch = orca_tab.Watch("chat-a", self.in_front)
        for step in range(30):
            self.assertFalse(watch.back(step / 10))
        self.assertEqual(self.asked, 0)

    def test_a_problem_while_watching_keeps_the_popup(self):
        def broken(*args):
            raise TypeError("unhashable type: 'dict'")
        with patch.object(orca_tab, "showing", broken):
            self.assertFalse(orca_tab.Watch("chat-a", self.in_front).back(1.0))
        self.assertFalse(orca_tab.Watch("chat-a", broken).back(1.0))

    def test_no_chat_reads_nothing(self):
        with patch.object(orca_tab, "showing", side_effect=AssertionError("read")):
            for chat in ("", None, "bot-group-member-x"):
                self.assertFalse(orca_tab.Watch(chat, self.in_front).back(1.0))


class FakeWindow:
    """Stands in for the popup window process: shows nothing and ends by itself after `life` seconds."""
    life = 6.0

    def __init__(self, *args, **kwargs):
        self.started = time.monotonic()
        self.returncode = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def poll(self):
        if self.returncode is None and time.monotonic() - self.started > self.life:
            self.returncode = 0
        return self.returncode

    def kill(self):
        self.returncode = 1

    def wait(self, timeout=None):
        return self.returncode


class ShortWindow(FakeWindow):
    life = 2.0


class PopupTests(unittest.TestCase):
    """The whole popup: each kind closes on its chat, and nothing is answered for it."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="back_to_chat_"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.orca = self.base / "orca"
        self.log = self.base / "log.txt"
        self.front = "orca.exe" if os.name == "nt" else "orca"
        self.config = ask_config.default_values() | {"ATTACH_DIR": str(self.base / "attach"), "WAIT_SEC": 30}
        self.opened = []
        for target, name, value in (
            (ask_config, "LIVE", self.base / "live"), (ask_config, "HISTORY", self.base / "history"),
            (ask_config, "LAST_CALL", self.base / "lastcall"), (ask_popup, "LOG", str(self.log)),
            (ask_popup.lifecycle, "inactive", lambda: False), (ask_popup, "idle_sec", lambda: 0),
            (ask_popup, "front_exe", lambda: self.front), (ask_popup, "away_supported", lambda: False),
            (ask_popup, "open_chat", lambda *args: self.opened.append(args) or ""),
            (ask_config, "load", lambda: (self.config, None)),
        ):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        ask_config.LIVE.mkdir()
        env = patch.dict(os.environ, {"ORCA_USER_DATA_PATH": str(self.orca), "ORCA_AGENT_SESSION_ID": "chat-a"})
        env.start()
        self.addCleanup(env.stop)

    def hook(self, mode, data, window=FakeWindow):
        """Runs ask_popup.py the way Claude Code, the worker and OpenCode do. Returns (code, stdout, stderr, seconds)."""
        data = {"session_id": "s-" + uuid4().hex, "cwd": "", **data}
        out, err = io.StringIO(), io.StringIO()
        start = time.monotonic()
        with patch.object(sys, "argv", ["ask_popup.py", mode]), \
                patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(data).encode()))), \
                patch.object(ask_popup.subprocess, "Popen", window), redirect_stdout(out), redirect_stderr(err):
            code = ask_popup.main()
        return code, out.getvalue(), err.getvalue(), time.monotonic() - start

    def closed_here(self):
        return "closed: its chat is open in Orca" in self.log.read_text(encoding="utf-8")

    PRE = {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion",
           "tool_input": {"questions": [{"question": "Keep the old file?", "options": [{"label": "Yes"}, {"label": "No"}]}]}}
    STOP = {"hook_event_name": "Stop", "last_assistant_message": "Should I keep the old file?"}
    OTHER = {"agent": "Codex", "chat": "chat-a", "reply": False,
             "questions": [{"question": "Keep the old file?", "options": [{"label": "Yes"}]}]}
    OPENCODE = {"agent": "OpenCode", "chat": "chat-a", "reply": True,
                "questions": [{"question": "Keep the old file?", "options": [{"label": "Yes"}]}]}

    def assert_closed_without_answer(self, result):
        code, out, err, seconds = result
        self.assertTrue(self.closed_here(), self.log.read_text(encoding="utf-8"))
        self.assertLess(seconds, 3)
        self.assertEqual(code, 0)
        self.assertEqual(out, "")  # No answer and no refusal: the question waits in the chat.
        self.assertEqual(err, "")
        self.assertEqual(self.opened, [])  # Already there: the chat isn't opened again.
        self.assertEqual(list(ask_config.LIVE.glob("*.json")), [])

    def test_claude_code_question_closes_on_its_chat(self):
        make_record(self.orca, "chat-a")
        self.assert_closed_without_answer(self.hook("pre", self.PRE))

    def test_claude_code_reply_question_closes_on_its_chat(self):
        make_record(self.orca, "chat-a")
        self.assert_closed_without_answer(self.hook("stop", self.STOP))

    def test_other_agents_read_only_popup_closes_on_its_chat(self):
        make_record(self.orca, "chat-a")
        self.assert_closed_without_answer(self.hook("ask", self.OTHER))

    def test_opencode_popup_closes_on_its_chat(self):
        make_record(self.orca, "chat-a")
        self.assert_closed_without_answer(self.hook("ask", self.OPENCODE))

    def test_folded_popup_closes_on_its_chat(self):
        make_record(self.orca, "chat-a")
        sid = "s-" + uuid4().hex
        original = FakeWindow.__init__

        def fold(window, *args, **kwargs):  # The window folds itself into its icon as it starts.
            original(window, *args, **kwargs)
            live.path(sid, "min").write_text("0", encoding="utf-8")
        with patch.object(FakeWindow, "__init__", fold):
            self.assert_closed_without_answer(self.hook("pre", {**self.PRE, "session_id": sid}))
        self.assertFalse(live.path(sid, "min").exists())

    def test_mac_and_linux_front_names(self):
        for front in ("orca", "Orca.exe".lower()):
            with self.subTest(front=front):
                self.front = front
                self.assertTrue(ask_popup.orca_in_front())
        for front in ("", "code.exe", "orca-helper", "notorca"):
            with self.subTest(front=front):
                self.front = front
                self.assertFalse(ask_popup.orca_in_front())

    def assert_stays(self, mode, data, before=None):
        result = self.hook(mode, data, ShortWindow) if before is None else before()
        code, out, err, seconds = result
        self.assertFalse(self.closed_here(), self.log.read_text(encoding="utf-8"))
        self.assertGreaterEqual(seconds, ShortWindow.life)  # Open until the window itself ended.
        self.assertEqual(code, 0)

    def test_another_chat_does_not_close(self):
        make_record(self.orca, "chat-b")  # The same bot's other chat.
        self.assert_stays("pre", self.PRE)
        make_record(self.orca, "chat-a", workspace=REPO, parts={key("tabGroups", REPO): [
            {"id": "group-1", "activeTabId": orca_tab.TAB + "chat-elsewhere"}],
            key("unifiedTabs", REPO): [tab("chat-elsewhere")]})  # Another workspace in front.
        self.assert_stays("ask", self.OTHER)

    def test_orca_behind_does_not_close(self):
        make_record(self.orca, "chat-a")
        self.front = "code.exe" if os.name == "nt" else "code"
        self.assert_stays("pre", self.PRE)

    def test_started_answer_does_not_close(self):
        make_record(self.orca, "chat-a")
        for marker in ("typing", "hold"):
            with self.subTest(marker=marker):
                sid = "s-" + uuid4().hex
                original = ShortWindow.__init__

                def start(window, *args, **kwargs):  # An option was picked as the window opened.
                    original(window, *args, **kwargs)
                    live.path(sid, marker).write_text("1", encoding="utf-8")
                with patch.object(ShortWindow, "__init__", start):
                    self.assert_stays("pre", {**self.PRE, "session_id": sid})

    def test_no_record_or_no_chat_does_not_close(self):
        self.assert_stays("pre", self.PRE)  # No record at all.
        make_record(self.orca, "chat-a", parts={key("unifiedTabs", BOT): "changed"})
        self.assert_stays("pre", self.PRE)
        make_record(self.orca, "chat-a")
        with patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": ""}):
            self.assert_stays("pre", self.PRE)  # A Claude Code outside Orca's chats.
        self.assert_stays("ask", {**self.OTHER, "chat": "", "terminal": "pty-1"})  # An agent in a terminal.

    def test_a_record_of_another_shape_keeps_the_popup(self):
        for parts in ({key("activeWorktreeId"): {"id": "x"}}, {key("activeWorkspaceKey"): ["x"]}):
            with self.subTest(parts=parts):
                make_record(self.orca, "chat-a", parts=parts)
                self.assert_stays("pre", self.PRE)

    def test_settings_and_preview_never_watch(self):
        make_record(self.orca, "chat-a")
        with patch.object(orca_tab, "Watch", side_effect=AssertionError("watched")), \
                patch.object(ask_popup.subprocess, "Popen", ShortWindow), \
                patch.object(ask_popup, "mode", "settings", create=True):
            self.assertEqual(plugin_bridge.preview({}), {})
            # The settings window and its test popup run without a session or a list entry.
            spec = ask_popup.popup_spec(self.config, {"mode": "questions", "test": True, "questions": [
                {"question": "Test?", "options": [{"label": "A"}]}]}, "Ask Me", "#ffd23f", away=False)
            self.assertIsNone(ask_popup.run_ui({**spec, "chat_id": "chat-a"}))


if __name__ == "__main__":
    unittest.main()
