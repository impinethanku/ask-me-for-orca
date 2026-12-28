"""The popup closes by itself when the user goes back to Orca and opens the chat that asked.

Orca's record of its open tabs is made up here in the same form as Orca writes it (see orca_tab.py)."""

import io
import json
import os
from contextlib import contextmanager, redirect_stderr, redirect_stdout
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



def setUpModule():
    """Run inside an Orca chat, ORCA_USER_DATA_PATH names the real Orca folder: point it at an empty one."""
    empty = tempfile.mkdtemp(prefix="no_orca_")
    env = patch.dict(os.environ, {"ORCA_USER_DATA_PATH": empty})
    env.start()
    unittest.addModuleCleanup(env.stop)
    unittest.addModuleCleanup(shutil.rmtree, empty, ignore_errors=True)


BOT = "folder:5b1c0f3e-0000-4000-8000-000000000001"
REPO = "6d2a9e41-0000-4000-8000-000000000002::C:/work/repo"
CHAT_A = orca_tab.asker("chat-a")  # What shows the chat that asked in most tests: its own tab.

# A group room with two threads, and another room, as orchestration.db keeps them (make_rooms).
ROOM, THREAD, OTHER_THREAD, OTHER_ROOM = "room-7f3a", "thread-1c2d", "thread-9e8f", "room-0b5e"
MEMBER = orca_tab.GROUP_CHAT + "a1"  # A member of ROOM itself.
THREAD_MEMBER = orca_tab.GROUP_CHAT + "b2"  # A member of THREAD.
TERM, TERM2 = "tab-term-1", "tab-term-2"  # Terminal tabs: the tab id is also ORCA_TAB_ID in the terminal.
FLOAT_TERM, FLOAT_CHAT = "tab-float-1", "chat-floating"  # In the floating terminal panel.
PLACE_TABS = [{"id": "room-tab", "entityId": ROOM, "contentType": "room"},
              {"id": "thread-tab", "entityId": THREAD, "contentType": "room"},
              {"id": "other-thread-tab", "entityId": OTHER_THREAD, "contentType": "room"},
              {"id": "other-room-tab", "entityId": OTHER_ROOM, "contentType": "room"},
              {"id": TERM, "entityId": TERM, "contentType": "terminal"},
              {"id": TERM2, "entityId": TERM2, "contentType": "terminal"}]
FLOATING_TABS = [{"id": FLOAT_TERM, "entityId": FLOAT_TERM, "contentType": "terminal"},
                 {"id": orca_tab.TAB + FLOAT_CHAT, "entityId": FLOAT_CHAT, "contentType": "agent-session"}]
ROOMS = [{"id": ROOM, "hostId": "local", "name": "Team", "folder": "C:/work/team",
          "members": [{"sessionId": MEMBER}, {"sessionId": orca_tab.GROUP_CHAT + "c3"}],
          "threads": [{"id": THREAD, "members": [{"sessionId": THREAD_MEMBER, "botId": "bot-2"}]},
                      {"id": OTHER_THREAD, "members": [{"sessionId": orca_tab.GROUP_CHAT + "d4"}]}],
          "remoteMembers": [], "formerSessionIds": []},
         {"id": OTHER_ROOM, "hostId": "local", "members": [{"sessionId": orca_tab.GROUP_CHAT + "e5"}], "threads": []}]


def make_rooms(folder, rooms=None, raw=None, wal=False):
    """<folder>/orchestration.db with the table bot_groups, one row for each room (or the raw texts given)."""
    db = Path(folder, "orchestration.db")
    db.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db)
    try:
        if wal:
            connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE IF NOT EXISTS bot_groups (id TEXT PRIMARY KEY, record TEXT NOT NULL)")
        connection.execute("DELETE FROM bot_groups")
        rows = raw if raw is not None else [json.dumps(room) for room in (ROOMS if rooms is None else rooms)]
        connection.executemany("INSERT INTO bot_groups VALUES (?, ?)", [(f"row-{n}", text) for n, text in enumerate(rows)])
        connection.commit()
    finally:
        connection.close()
    return db


def key(*parts):
    return json.dumps(list(parts), separators=(",", ":"))


def workspace_key(workspace):
    """What Orca writes as activeWorkspaceKey: a repository's worktree gets "worktree:" before its id, a folder nothing."""
    return workspace if workspace.startswith("folder:") else "worktree:" + workspace


def tab(chat):
    return {"id": orca_tab.TAB + chat, "entityId": chat, "contentType": "agent-session"}


def layout(*group_ids):
    """Orca's tabGroupLayouts for these groups side by side: split nodes down to one leaf with a groupId for each."""
    node = leaf(group_ids[-1])
    for group_id in reversed(group_ids[:-1]):
        node = {"type": "split", "direction": "horizontal", "first": leaf(group_id), "second": node, "ratio": 0.5}
    return node


def leaf(group_id):
    """A group's node as Orca writes it."""
    return {"type": "leaf", "groupId": group_id}


def make_record(folder, open_chat="chat-a", workspace=BOT, profile="default", parts=None, wal=False):
    """profiles/<profile>/profile-state.db with workspace shown and open_chat as its open tab. Another chat of the
    same workspace, room, thread and terminal tabs (PLACE_TABS), the floating panel (FLOATING_TABS) and a repository
    workspace (whose open tab is also open_chat) are in it too. Unless parts give one, the shown workspace's layout
    has each of its groups on screen."""
    db = Path(folder, "profiles", profile, "profile-state.db")
    db.parent.mkdir(parents=True, exist_ok=True)
    other = REPO if workspace == BOT else BOT
    rows = {
        key("activeWorktreeId"): workspace,
        key("activeWorkspaceKey"): workspace_key(workspace),
        key("activeGroupIdByWorktree", workspace): "group-1",
        key("tabGroups", workspace): [{"id": "group-1", "activeTabId": orca_tab.TAB + open_chat},
                                      {"id": "group-2", "activeTabId": orca_tab.TAB + "chat-in-group-2"}],
        key("unifiedTabs", workspace): [*map(tab, dict.fromkeys([open_chat, "chat-b", "chat-in-group-2"])),
                                        {"id": "terminal-1", "entityId": "pty-1", "contentType": "terminal"},
                                        *PLACE_TABS],
        key("activeGroupIdByWorktree", other): "group-9",
        key("tabGroups", other): [{"id": "group-9", "activeTabId": orca_tab.TAB + "chat-elsewhere"}],
        key("unifiedTabs", other): [tab("chat-elsewhere")],
        key("activeGroupIdByWorktree", orca_tab.FLOATING): "group-f",
        key("tabGroups", orca_tab.FLOATING): [{"id": "group-f", "activeTabId": FLOAT_TERM}],
        key("unifiedTabs", orca_tab.FLOATING): FLOATING_TABS,
    }
    rows.update(parts or {})
    groups = rows.get(key("tabGroups", workspace))
    if key("tabGroupLayouts", workspace) not in rows and isinstance(groups, list) and groups and \
            all(isinstance(g, dict) and "id" in g for g in groups):
        rows[key("tabGroupLayouts", workspace)] = layout(*(g["id"] for g in groups))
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


def show_view(folder, text, profile="default"):
    """The profile's active-view.json as Orca writes it, to a new file that takes its place; given a name, that view."""
    path = Path(folder, "profiles", profile, orca_tab.VIEW)
    path.with_suffix(".tmp").write_text(json.dumps({"activeView": text}) if text.isalpha() else text, encoding="utf-8")
    os.replace(path.with_suffix(".tmp"), path)


NOT_CHAT_TABS = [{"id": "terminal-1", "entityId": "pty-1", "contentType": "terminal"},
                 {"id": "editor-1", "entityId": "C:/work/repo/a.txt", "contentType": "editor"},
                 {"id": "browser-1", "entityId": "page-1", "contentType": "browser"},
                 {"id": "room-1", "entityId": "bot-group-member-x", "contentType": "room"},
                 {"id": "settings-1", "entityId": "x", "contentType": "settings"}]  # The last is of a kind not known.


def screen_record(folder, *active, in_use="group-1"):
    """A record of the bot's home with one group for each tab id in active, all on screen side by side."""
    return make_record(folder, "chat-b", parts={
        key("activeGroupIdByWorktree", BOT): in_use,
        key("tabGroups", BOT): [{"id": f"group-{n}", "activeTabId": tab_id} for n, tab_id in enumerate(active, 1)],
        key("unifiedTabs", BOT): [tab("chat-a"), tab("chat-b"), tab(MEMBER), tab(THREAD_MEMBER), *NOT_CHAT_TABS,
                                  *PLACE_TABS]})


class RecordTests(unittest.TestCase):
    """Reading the open tab from Orca's record."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="orca_tab_"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def on_screen(self, chat):
        """Whether this chat is on screen, as a popup asks it: True, False (surely not) or None (not known)."""
        return orca_tab.on_screen(orca_tab.asker(chat, folder=self.folder), self.folder)

    def in_use(self):
        """What the tab open in the group in use shows, or None."""
        return orca_tab.active_place(orca_tab.session(orca_tab.state_db(self.folder)))

    def test_the_open_chat_is_the_one_that_asked(self):
        make_record(self.folder, "chat-a")
        self.assertIs(self.on_screen("chat-a"), True)
        self.assertIs(self.on_screen("orca_session_id:chat-a"), True)  # As Orca's CLI names it.

    def test_another_chat_or_workspace_is_not(self):
        make_record(self.folder, "chat-a")
        self.assertIs(self.on_screen("chat-b"), False)  # Same bot, another chat.
        self.assertIs(self.on_screen("chat-in-group-2"), True)  # Open in a group not in use, but on screen.
        self.assertEqual(self.in_use(), ("chat", "chat-a"))  # The group in use shows only its own.
        self.assertIs(self.on_screen("chat-elsewhere"), False)  # Open in a workspace not shown.
        self.assertIs(self.on_screen("stale-chat"), False)  # Only the older table names it.
        make_record(self.folder, "chat-a", workspace=REPO)
        self.assertIs(self.on_screen("chat-a"), True)
        self.assertIs(self.on_screen("chat-elsewhere"), False)

    def test_the_workspace_shown_goes_by_both_of_its_names(self):
        id_, key_ = key("activeWorktreeId"), key("activeWorkspaceKey")
        cases = {  # The workspace shown, what each changes, and whether its open chat is on screen then.
            "worktree, both": (REPO, {}, True),
            "worktree, only its key": (REPO, {id_: None}, True),
            "worktree, only its id": (REPO, {key_: None}, True),
            "folder, only its key": (BOT, {id_: None}, True),
            "folder, only its id": (BOT, {key_: None}, True),
            "another worktree of the repository": (REPO, {key_: workspace_key(REPO + "-2")}, None),
            "a key with no kind": (REPO, {key_: REPO}, None),
            "a key of another kind": (REPO, {id_: None, key_: "person:" + REPO}, None),
            "a key with no id": (REPO, {key_: "worktree:"}, None),
            "only a key with no id": (REPO, {id_: None, key_: "worktree:"}, None),
        }
        for name, (workspace, parts, expected) in cases.items():
            with self.subTest(name):
                make_record(self.folder, "chat-a", workspace=workspace, parts=parts)
                self.assertIs(self.on_screen("chat-a"), expected)
                self.assertIs(self.on_screen("chat-b"), expected and False)

    def test_no_chat_never_matches(self):
        make_record(self.folder, "bot-group-member-1")
        for chat in ("", None, "orca_session_id:"):
            with self.subTest(chat=chat):
                self.assertIsNone(self.on_screen(chat))
        self.assertIs(self.on_screen("bot-group-member-1"), True)  # A room member's own chat tab.

    def test_missing_or_changed_record_is_not_known(self):
        self.assertIsNone(self.on_screen("chat-a"))  # No record at all.
        self.assertIsNone(orca_tab.state_db(self.folder / "nowhere"))
        db = make_record(self.folder, "chat-a")
        beside = tab("chat-in-group-2")  # The other group's tab stays readable: only what each case names is not.
        cases = {  # What each changes, and whether the chat is on screen then: None is not known, False surely not.
            "workspaces disagree": ({key("activeWorkspaceKey"): workspace_key(REPO)}, None),
            "no workspace": ({key("activeWorktreeId"): None, key("activeWorkspaceKey"): None}, None),
            "no group": ({key("activeGroupIdByWorktree", BOT): None}, None),
            "groups not a list": ({key("tabGroups", BOT): {"group-1": orca_tab.TAB + "chat-a"}}, None),
            "tab is not a chat": ({key("tabGroups", BOT): [{"id": "group-1", "activeTabId": "terminal-1"}]}, False),
            "tab list says another chat": ({key("unifiedTabs", BOT): [{**tab("chat-a"), "entityId": "chat-b"}, beside]}, None),
            "tab list says not a chat": ({key("unifiedTabs", BOT): [{**tab("chat-a"), "contentType": "editor"}, beside]}, False),
            "tab missing from tab list": ({key("unifiedTabs", BOT): [tab("chat-b"), beside]}, None),
        }
        for name, (parts, expected) in cases.items():
            with self.subTest(name):
                make_record(self.folder, "chat-a", parts=parts)
                self.assertIs(self.on_screen("chat-a"), expected)
                self.assertEqual(self.in_use(), ("terminal", "terminal-1") if name == "tab is not a chat" else None)
        with self.subTest("payload is not JSON"):
            make_record(self.folder, "chat-a")
            with sqlite3.connect(db) as connection:
                connection.execute("UPDATE profile_state_document_parts SET payload = '{oops' WHERE part_key = ?",
                                   (key("tabGroups", BOT),))
            connection.close()
            self.assertIsNone(self.on_screen("chat-a"))
        with self.subTest("no such table"):
            with sqlite3.connect(db) as connection:
                connection.execute("DROP TABLE profile_state_document_parts")
            connection.close()
            self.assertIsNone(self.on_screen("chat-a"))
        with self.subTest("not a database"):
            db.write_bytes(b"not sqlite at all" * 100)
            self.assertIsNone(self.on_screen("chat-a"))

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
                self.assertIsNone(orca_tab.active_place(orca_tab.session(db)))
                self.assertIsNone(self.on_screen("chat-a"))
        with self.subTest("nested too deep to read"):
            db = make_record(self.folder, "chat-a")
            with sqlite3.connect(db) as connection:
                connection.execute("UPDATE profile_state_document_parts SET payload = ? WHERE part_key = ?",
                                   ("[" * 100000, key("tabGroups", BOT)))
                connection.execute("INSERT INTO profile_state_document_parts VALUES ('workspaceSession', ?, '1')",
                                   ("[" * 100000,))
            connection.close()
            self.assertIsNone(orca_tab.active_place(orca_tab.session(db)))
            self.assertIsNone(self.on_screen("chat-a"))
        with self.subTest("a key that is not text"):
            db = make_record(self.folder, "chat-a")
            with sqlite3.connect(db) as connection:
                connection.execute("INSERT INTO profile_state_document_parts VALUES ('workspaceSession', ?, '1')", (b"\xff",))
            connection.close()
            self.assertEqual(orca_tab.active_place(orca_tab.session(db)), ("chat", "chat-a"))
            self.assertIs(self.on_screen("chat-a"), True)

    def test_a_folder_that_cannot_be_a_path_is_not_known(self):
        self.assertIsNone(orca_tab.state_db("bad\0folder"))
        self.assertIsNone(orca_tab.on_screen(CHAT_A, "bad\0folder"))
        env = {k: v for k, v in os.environ.items() if k != "ORCA_USER_DATA_PATH"}
        with patch.dict(os.environ, env, clear=True), \
                patch.object(lifecycle, "read_alive", return_value={"profile": "bad\0folder"}):  # The worker's own file.
            self.assertIsNone(orca_tab.on_screen(CHAT_A))

    def test_the_profile_written_last_is_the_one_in_use(self):
        old = make_record(self.folder, "chat-a", profile="work")
        new = make_record(self.folder, "chat-b", profile="home")
        os.utime(old, (time.time() - 60, time.time() - 60))
        self.assertEqual(orca_tab.state_db(self.folder), new)
        self.assertIs(self.on_screen("chat-b"), True)
        self.assertIs(self.on_screen("chat-a"), False)

    def test_reading_leaves_orca_free_to_write(self):
        db = make_record(self.folder, "chat-a", wal=True)
        orca = sqlite3.connect(db, timeout=0, isolation_level=None)  # Orca keeps its file open in WAL mode.
        try:
            for _ in range(3):
                self.assertIs(self.on_screen("chat-a"), True)
                orca.execute("BEGIN IMMEDIATE")  # Would fail at once if the read had left a lock behind.
                orca.execute("UPDATE profile_state_document_parts SET payload = payload WHERE part_key = ?",
                             (key("activeWorktreeId"),))
                orca.execute("COMMIT")
        finally:
            orca.close()
        make_record(self.folder, "chat-a")
        self.assertIs(self.on_screen("chat-a"), True)
        exclusive = sqlite3.connect(db, timeout=0, isolation_level=None)
        try:
            exclusive.execute("BEGIN EXCLUSIVE")
            exclusive.execute("ROLLBACK")
        finally:
            exclusive.close()

    def test_on_screen_sees_every_group_and_does_not_guess(self):
        """on_screen goes by the same rule as the popup appearing (screen_chats), in one read of the record."""
        def shows(*active, in_use="group-1"):
            screen_record(self.folder, *active, in_use=in_use)
            return orca_tab.on_screen(CHAT_A, self.folder)
        self.assertIs(shows(orca_tab.TAB + "chat-a"), True)
        self.assertIs(shows("terminal-1", orca_tab.TAB + "chat-a"), True)  # In the group not in use.
        self.assertIs(shows("terminal-1", orca_tab.TAB + "chat-a", in_use="group-2"), True)
        for active in (("terminal-1",), ("editor-1",), ("browser-1",), ("room-1",), (orca_tab.TAB + "chat-b",),
                       ("terminal-1", orca_tab.TAB + "chat-b")):
            with self.subTest(active=active):
                self.assertIs(shows(*active), False)
        self.assertIsNone(shows("settings-1"))  # A tab of a kind not known.
        self.assertIsNone(shows("terminal-1", "settings-1"))
        self.assertIs(shows(orca_tab.TAB + "chat-a", "settings-1"), True)  # The group in use still counts.
        self.assertIsNone(shows("settings-1", orca_tab.TAB + "chat-a"))  # The other group alone is not known.
        self.assertIsNone(orca_tab.on_screen(CHAT_A, self.folder / "nowhere"))  # No record.
        self.assertIsNone(orca_tab.on_screen(frozenset(), self.folder))
        self.assertIsNone(orca_tab.on_screen(orca_tab.asker("", ""), self.folder))
        self.assertIsNone(orca_tab.on_screen(orca_tab.asker(orca_tab.GROUP_CHAT + "x", folder=self.folder), self.folder))
        reads = []
        real = orca_tab.session
        with patch.object(orca_tab, "session", lambda db: reads.append(db) or real(db)):
            shows("terminal-1", orca_tab.TAB + "chat-a")
        self.assertEqual(len(reads), 1)

    def test_several_orca_windows_are_not_known(self):
        listed = screen_record(self.folder, orca_tab.TAB + "chat-b").with_name("window-list.json")
        main, other = {"windowKey": "main", "kind": "main"}, {"windowKey": "w2", "kind": "detached"}
        self.assertIs(orca_tab.on_screen(CHAT_A, self.folder), False)  # No file: one window.
        for text, on_screen in ((json.dumps({"version": 1, "windows": [main, other]}), None),
                                (json.dumps({"version": 1, "windows": [main]}), False),
                                (json.dumps({"version": 1, "windows": [main, "w2", {}]}), False),
                                # A list that can't be read may name another window: not known.
                                (json.dumps({"version": 2, "windows": [main, other]}), None),
                                (json.dumps({"version": 1, "windows": {"w2": other}}), None),
                                (json.dumps([main, other]), None), ("{oops", None), ("[" * 100000, None)):
            with self.subTest(text=text[:80]):
                listed.write_text(text, encoding="utf-8")
                self.assertIs(orca_tab.on_screen(CHAT_A, self.folder), on_screen)
        listed.write_text(json.dumps({"version": 1, "windows": [main, other]}), encoding="utf-8")
        self.assertIs(orca_tab.on_screen(orca_tab.asker("chat-b"), self.folder), True)

    def test_a_view_other_than_the_workspace_shows_none_of_its_tabs(self):
        def seen(places):
            return orca_tab.on_screen(places, self.folder)
        term, room = frozenset({("terminal", TERM)}), frozenset({("chat", MEMBER), ("room", ROOM)})
        screen_record(self.folder, orca_tab.TAB + "chat-a", TERM, "room-tab")
        self.assertEqual([seen(places) for places in (CHAT_A, term, room)], [True] * 3)  # No file: the workspace.
        for view in ("settings", "tasks", "automations", "space", "skills", "plugins", "artifacts", "mobile"):
            with self.subTest(view=view):
                show_view(self.folder, view)
                self.assertEqual([seen(places) for places in (CHAT_A, term, room)], [False] * 3)
                self.assertIsNone(seen(room - {("room", ROOM)} | {orca_tab.NOT_KNOWN}))
                self.assertIsNone(seen(frozenset({("terminal", FLOAT_TERM)})))  # The panel may be open over it.
        for view in ("activity", "somethingnew"):  # The first shows a terminal; the other is not known.
            with self.subTest(view=view):
                show_view(self.folder, view)
                self.assertEqual([seen(places) for places in (CHAT_A, term, room)], [None] * 3)
        show_view(self.folder, "terminal")
        self.assertIs(seen(CHAT_A), True)
        # A file that is there but can't be read as a view: not known.
        for text in ("{oops", "[]", "{}", '{"activeView": null}', '{"activeView": ["settings"]}', "[" * 100000):
            with self.subTest(text=text[:80]):
                show_view(self.folder, text)
                self.assertIsNone(seen(CHAT_A))
        show_view(self.folder, "settings")
        db = make_record(self.folder, "chat-a", parts={key("tabGroupLayouts", BOT): "changed"})
        self.assertIsNot(seen(CHAT_A), True)  # Not even through the group in use.
        listed = db.with_name("window-list.json")
        listed.write_text(json.dumps({"version": 1, "windows": [{"windowKey": "w2", "kind": "detached"}]}), encoding="utf-8")
        self.assertIsNone(seen(CHAT_A))
        listed.unlink()
        db.write_bytes(b"not a database")
        self.assertIsNone(seen(CHAT_A))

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
    """How long the chat has to stay open, and how often the front window is asked. Orca writes its record when
    the open tab changes, so here the record's files change with it. The macOS and Linux way unless a test says.
    self.open is what on_screen gives: True, the chat that asked is on screen; False, it surely is not (another chat,
    a terminal); None, the screen can't be known."""

    def setUp(self):
        self.open = True
        self.front = True
        self.asked = 0
        self.reads = 0

        def on_screen(chat, folder=None):
            self.reads += 1
            return self.open
        for name, value in (("on_screen", on_screen), ("stamp", lambda folder=None: self.open), ("FRONT_FIRST", False)):
            p = patch.object(orca_tab, name, value)
            p.start()
            self.addCleanup(p.stop)

    def in_front(self):
        self.asked += 1
        return self.front

    def test_passing_through_does_not_close(self):
        watch = orca_tab.Watch(CHAT_A, self.in_front)
        self.assertFalse(watch.back(0.0))
        self.assertFalse(watch.back(0.3))
        self.open = False  # Gone on to another chat.
        self.assertFalse(watch.back(0.6))
        self.open = True
        self.assertFalse(watch.back(0.9))
        self.assertFalse(watch.back(1.2))
        self.assertTrue(watch.back(1.2 + orca_tab.DWELL_SEC))

    def test_closes_within_a_second_of_staying(self):
        self.open = False  # On another chat when the popup appears, then on to the chat that asked.
        watch = orca_tab.Watch(CHAT_A, self.in_front)
        self.assertFalse(watch.back(0.0))
        self.open = True
        now, closed = 1.0, None
        while closed is None and now < 6:
            if watch.back(now):
                closed = now
            now = round(now + 0.1, 3)  # run_ui's loop.
        self.assertIsNotNone(closed)
        self.assertGreaterEqual(closed - 1.0, orca_tab.DWELL_SEC)
        self.assertLessEqual(closed - 1.0, orca_tab.DWELL_SEC + orca_tab.CHECK_SEC + 0.1)

    def test_orca_behind_does_not_close_and_is_asked_less_often(self):
        self.front = False
        watch = orca_tab.Watch(CHAT_A, self.in_front)
        for step in range(30):  # Three seconds of run_ui's loop.
            self.assertFalse(watch.back(step / 10))
        self.assertLessEqual(self.asked, 3 / orca_tab.BEHIND_SEC + 1)

    def test_front_window_is_not_asked_while_another_chat_is_open(self):
        self.open = False
        watch = orca_tab.Watch(CHAT_A, self.in_front)
        for step in range(30):
            self.assertFalse(watch.back(step / 10))
        self.assertEqual(self.asked, 0)

    def test_a_long_stay_on_a_screen_not_known_still_sees_another_chat(self):
        """macOS and Linux: Orca in front on a screen not known (a tab of a kind not known) until the front window is
        asked only every BEHIND_MAX_SEC, then a few seconds on another chat, then the chat that asked. Only the asks
        are spaced out, not the reads."""
        self.open, self.front = None, True  # The screen can't be known.
        watch = orca_tab.Watch(CHAT_A, self.in_front)
        step, asked = 0, 0
        while step < 200 * 10 or self.asked == asked:  # Leave just after an ask: the longest wait for the next.
            asked = self.asked
            self.assertFalse(watch.back(step / 10))
            step += 1
        self.assertLessEqual(self.asked, 50)  # About 45 asks in 200 seconds: a tenth of the time, up to 10 s.
        self.open = False  # Another chat, for 3 seconds.
        for _ in range(30):
            self.assertFalse(watch.back(step / 10))
            step += 1
        self.open, back = True, step / 10  # Then the chat that asked.
        closed = next((n / 10 for n in range(step, step + 300) if watch.back(n / 10)), None)
        self.assertIsNotNone(closed)
        self.assertLessEqual(closed - back, orca_tab.DWELL_SEC + orca_tab.READ_GAP_SEC + orca_tab.CHECK_SEC + 0.1)

    def test_opening_the_chat_after_a_long_stay_elsewhere_asks_often_again(self):
        """After a long stay on a screen not known, the chat that asked is opened and the user goes straight
        to another app and back: the gap that grew there is not carried over."""
        self.open, self.front = None, True
        watch = orca_tab.Watch(CHAT_A, self.in_front)
        for step in range(200 * 10):
            self.assertFalse(watch.back(step / 10))
        self.open, self.front = True, False  # Opens the chat, and at once another app.
        for step in range(2000, 2030):
            self.assertFalse(watch.back(step / 10))
        self.front = True  # Back in Orca, on the chat that asked.
        closed = next((step / 10 for step in range(2030, 2330) if watch.back(step / 10)), None)
        self.assertIsNotNone(closed)
        self.assertLessEqual(closed - 203.0, orca_tab.BEHIND_SEC + orca_tab.DWELL_SEC + orca_tab.CHECK_SEC + 0.1)

    def test_a_short_look_at_the_chat_after_a_long_stay_elsewhere_asks_often_again(self):
        """macOS and Linux: after a long stay on a screen not known, the chat that asked is opened for a moment,
        then the user goes back to that screen and on to another app: the late ask from before is not waited for, so
        coming back to the chat closes the popup."""
        self.open, self.front = None, True
        watch = orca_tab.Watch(CHAT_A, self.in_front)
        step, asked = 0, 0
        while step < 200 * 10 or self.asked == asked:  # Leave just after an ask: the longest wait for the next.
            asked = self.asked
            self.assertFalse(watch.back(step / 10))
            step += 1
        self.open = True  # The chat that asked, for a second.
        for _ in range(10):
            self.assertFalse(watch.back(step / 10))
            step += 1
        self.open = None  # Back to the screen not known, then at once another app for 3 seconds.
        for _ in range(5):
            self.assertFalse(watch.back(step / 10))
            step += 1
        self.front = False
        for _ in range(30):
            self.assertFalse(watch.back(step / 10))
            step += 1
        self.open, self.front, back = True, True, step / 10  # Back in Orca, on the chat that asked.
        closed = next((n / 10 for n in range(step, step + 300) if watch.back(n / 10)), None)
        self.assertIsNotNone(closed)
        self.assertLessEqual(closed - back, orca_tab.DWELL_SEC + orca_tab.READ_GAP_SEC + orca_tab.CHECK_SEC + 0.1)

    def assert_closes_on_coming_back(self, windows):
        """The chat is already open in Orca and the user is in another app; coming back changes nothing in the record."""
        self.front = False
        with patch.object(orca_tab, "FRONT_FIRST", windows):
            watch = orca_tab.Watch(CHAT_A, self.in_front)
            for step in range(50):
                self.assertFalse(watch.back(step / 10))
            self.front = True
            now, closed = 5.0, None
            while closed is None and now < 10:
                if watch.back(now):
                    closed = now
                now = round(now + 0.1, 3)
        self.assertIsNotNone(closed)
        self.assertLessEqual(closed - 5.0, orca_tab.BEHIND_SEC + orca_tab.DWELL_SEC + orca_tab.CHECK_SEC)
        return watch

    def test_coming_back_to_a_chat_already_open_closes(self):
        self.assert_closes_on_coming_back(windows=False)
        self.assertEqual(self.reads, 1)  # Read once; after that only the front window is asked.

    def test_windows_coming_back_to_a_chat_already_open_closes(self):
        self.assert_closes_on_coming_back(windows=True)
        self.assertEqual(self.reads, 1)  # Read once, when Orca came to the front.

    def test_windows_reads_nothing_while_orca_is_behind(self):
        self.front = False
        changes = iter(range(10 ** 6))
        with patch.object(orca_tab, "FRONT_FIRST", True), patch.object(orca_tab, "stamp", lambda folder=None: next(changes)):
            watch = orca_tab.Watch(CHAT_A, self.in_front)
            for step in range(100):
                self.assertFalse(watch.back(step / 10))
        self.assertEqual(self.reads, 0)
        self.assertLessEqual(self.asked, 10 / orca_tab.BEHIND_SEC + 1)

    def test_a_record_still_being_written_is_read_again_before_closing(self):
        changes = iter(range(10 ** 6))
        with patch.object(orca_tab, "stamp", lambda folder=None: next(changes)):  # Orca writes all the time.
            self.open = False
            watch = orca_tab.Watch(CHAT_A, self.in_front)
            self.assertFalse(watch.back(0.0))
            self.open = True
            now, closed = 1.0, None
            while closed is None and now < 6:
                if watch.back(now):
                    closed = now
                now = round(now + 0.1, 3)
        self.assertIsNotNone(closed)  # A record that never rests still lets the popup close.
        self.assertLessEqual(closed - 1.0, orca_tab.DWELL_SEC + orca_tab.READ_GAP_SEC + orca_tab.CHECK_SEC)

    def test_a_chat_already_open_closes_only_after_coming_back(self):
        """The popup appears with Orca in front on the chat that asked: being there already is not coming back."""
        for windows in (False, True):
            with self.subTest(windows=windows), patch.object(orca_tab, "FRONT_FIRST", windows):
                self.open, self.front, self.reads = True, True, 0
                watch = orca_tab.Watch(CHAT_A, self.in_front)
                for step in range(50):
                    self.assertFalse(watch.back(step / 10))
                reads = self.reads
                self.front = False  # Another app.
                for step in range(50, 80):
                    self.assertFalse(watch.back(step / 10))
                self.front = True
                closed = next((step / 10 for step in range(80, 140) if watch.back(step / 10)), None)
                self.assertIsNotNone(closed)
                self.assertLessEqual(closed - 8.0, orca_tab.BEHIND_SEC + orca_tab.DWELL_SEC + orca_tab.CHECK_SEC)
                self.assertLessEqual(self.reads - reads, 1)  # No more reads than before.

    def test_back_from_another_app_through_a_screen_not_known_closes(self):
        """A screen that can't be known is shown while the user is in another app; back in Orca, they open the chat."""
        for windows in (False, True):
            with self.subTest(windows=windows), patch.object(orca_tab, "FRONT_FIRST", windows):
                self.open, self.front = None, True  # The screen can't be known.
                watch = orca_tab.Watch(CHAT_A, self.in_front)
                for step in range(30):
                    self.assertFalse(watch.back(step / 10))
                self.front = False  # Another app.
                for step in range(30, 80):
                    self.assertFalse(watch.back(step / 10))
                self.front = True  # Back in Orca, still on that screen.
                for step in range(80, 110):
                    self.assertFalse(watch.back(step / 10))
                self.open = True  # Then on to the chat that asked.
                closed = next((step / 10 for step in range(110, 200) if watch.back(step / 10)), None)
                self.assertIsNotNone(closed)
                self.assertLessEqual(closed - 11.0, orca_tab.DWELL_SEC + orca_tab.CHECK_SEC + 0.1)

    def test_not_knowing_is_not_having_been_elsewhere(self):
        for windows in (False, True):
            with self.subTest(windows=windows), patch.object(orca_tab, "FRONT_FIRST", windows):
                self.open, self.front = True, None  # The front window can't be told.
                watch = orca_tab.Watch(CHAT_A, self.in_front)
                for step in range(30):
                    self.assertFalse(watch.back(step / 10))
                self.front = True
                for step in range(30, 60):
                    self.assertFalse(watch.back(step / 10))
                self.open = None  # The record can't be read, then shows the chat again.
                for step in range(60, 80):
                    self.assertFalse(watch.back(step / 10))
                self.open = True
                for step in range(80, 110):
                    self.assertFalse(watch.back(step / 10))

    def test_a_problem_while_watching_keeps_the_popup(self):
        def broken(*args):
            raise TypeError("unhashable type: 'dict'")
        with patch.object(orca_tab, "on_screen", broken):
            self.assertFalse(orca_tab.Watch(CHAT_A, self.in_front).back(1.0))
        self.assertFalse(orca_tab.Watch(CHAT_A, broken).back(1.0))

    def test_no_place_reads_nothing(self):
        with patch.object(orca_tab, "session", side_effect=AssertionError("read")):
            for places in (frozenset(), None, "chat-a", frozenset({orca_tab.NOT_KNOWN}), [["chat"]]):
                self.assertFalse(orca_tab.Watch(places, self.in_front).back(1.0))


class WatchCostTests(unittest.TestCase):
    """What an open popup costs over 10 minutes while another chat is open: reads of the record, and processes
    started to ask for the front window (two per ask on macOS and Linux, none on Windows). A fake clock in steps
    of run_ui's loop; the record either rests or is written every CHECK_SEC."""
    MINUTES = 10

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="orca_cost_"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.db = make_record(self.folder, "chat-b")
        self.reads = self.asks = 0
        real = orca_tab.session

        def session(db):  # The one read of the record, for both the open tab and the rest of the screen.
            self.reads += 1
            return real(db)
        p = patch.object(orca_tab, "session", session)
        p.start()
        self.addCleanup(p.stop)

    def run_for(self, windows, front, written, places=CHAT_A):
        def in_front():
            self.asks += 1
            return front
        seconds = self.MINUTES * 60
        with patch.object(orca_tab, "FRONT_FIRST", windows, create=True):
            watch = orca_tab.Watch(places, in_front, self.folder)
            for step in range(seconds * 10):
                now = step / 10
                if written and step % round(orca_tab.CHECK_SEC * 10) == 0:
                    ns = 10 ** 18 + step * 10 ** 6
                    os.utime(self.db, ns=(ns, ns))
                self.assertFalse(watch.back(now))
        return self.reads, 0 if windows else 2 * self.asks

    def assert_cost(self, windows, front, written, reads, processes):
        got_reads, got_processes = self.run_for(windows, front, written)
        self.assertLessEqual(got_reads, reads)
        self.assertLessEqual(got_processes, processes)

    def test_orca_behind(self):
        gap = self.MINUTES * 60 / orca_tab.READ_GAP_SEC + 1
        for windows, written, reads in ((True, False, 0), (True, True, 0), (False, False, 1), (False, True, gap)):
            with self.subTest(windows=windows, written=written):
                self.reads = self.asks = 0
                self.assert_cost(windows, False, written, reads, 0)

    def test_orca_in_front_on_another_chat(self):
        gap = self.MINUTES * 60 / orca_tab.READ_GAP_SEC + 1
        for windows, written, reads in ((True, False, 1), (True, True, gap), (False, False, 1), (False, True, gap)):
            with self.subTest(windows=windows, written=written):
                self.reads = self.asks = 0
                self.assert_cost(windows, True, written, reads, 0)

    def test_orca_in_front_on_a_tab_that_is_not_a_chat(self):
        """A terminal on screen is elsewhere: it is read as often as another chat, and no front window is asked."""
        screen_record(self.folder, "terminal-1")
        gap = self.MINUTES * 60 / orca_tab.READ_GAP_SEC + 1
        for windows, written, reads in ((True, False, 1), (True, True, gap), (False, False, 1), (False, True, gap)):
            with self.subTest(windows=windows, written=written):
                self.reads = self.asks = 0
                self.assert_cost(windows, True, written, reads, 0)

    def test_orca_behind_with_the_chat_open(self):
        """macOS and Linux ask for the front window while the chat is open: once a second was 1200 processes."""
        make_record(self.folder, "chat-a")
        for written in (False, True):
            with self.subTest(written=written):
                self.reads = self.asks = 0
                self.assert_cost(False, False, written, 100, 200)

    def test_coming_back_after_an_hour_behind_closes_in_time(self):
        make_record(self.folder, "chat-a")
        front = False

        def in_front():
            self.asks += 1
            return front
        with patch.object(orca_tab, "FRONT_FIRST", False):
            watch = orca_tab.Watch(CHAT_A, in_front, self.folder)
            step = 0
            while step < 3600 * 10 or self.asks == asked:  # Come back just after an ask: the longest wait.
                asked = self.asks
                self.assertFalse(watch.back(step / 10))
                step += 1
            front, back, closed = True, step / 10, None
            while closed is None and step / 10 < back + 30:
                if watch.back(step / 10):
                    closed = step / 10
                step += 1
        self.assertIsNotNone(closed)
        self.assertLessEqual(closed - back, orca_tab.BEHIND_MAX_SEC + orca_tab.DWELL_SEC + orca_tab.CHECK_SEC)


    def test_a_room_or_a_terminal_costs_what_a_chat_costs(self):
        """The room is read once for the popup, not while watching: the record and the front window are read as
        often as for a chat."""
        make_rooms(self.folder)
        room = orca_tab.asker(MEMBER, folder=self.folder)
        self.assertIn(("room", ROOM), room)
        self.MINUTES = 2
        with patch.object(orca_tab, "room_of", side_effect=AssertionError("room read while watching")):
            for windows, front, written in ((True, True, False), (True, True, True), (True, False, True),
                                            (False, True, False), (False, True, True), (False, False, True)):
                with self.subTest(windows=windows, front=front, written=written):
                    costs = []
                    for places in (CHAT_A, room, orca_tab.asker("", TERM)):
                        self.reads = self.asks = 0
                        costs.append(self.run_for(windows, front, written, places))
                    self.assertEqual(costs[1], costs[0])
                    self.assertEqual(costs[2], costs[0])

class ScreenTests(unittest.TestCase):
    """Each row of the table of what closes the popup, on real records of Orca's screen, the Windows way (FRONT_FIRST)
    and the macOS and Linux way. "Sees" is staying DWELL_SEC with Orca in front. A fake clock in steps of run_ui's
    loop; each change of screen is a new write of the record."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="orca_screen_"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.front, self.step, self.writes = True, 0, 0

    def show(self, *active, in_use="group-1"):
        db = screen_record(self.folder, *active, in_use=in_use)
        self.writes += 1
        ns = 10 ** 18 + self.writes * 10 ** 9  # Each write leaves a new time, as Orca's would.
        os.utime(db, ns=(ns, ns))

    def run_for(self, watch, seconds):
        """When the popup closed within these seconds, or None."""
        for _ in range(round(seconds * 10)):
            now, self.step = self.step / 10, self.step + 1
            if watch.back(now):
                return now
        return None

    def watch(self, *active, in_use="group-1", places=CHAT_A):
        self.show(*active, in_use=in_use)
        watch = orca_tab.Watch(places, lambda: self.front, self.folder)
        self.assertIsNone(self.run_for(watch, 3))
        return watch

    def assert_closes_on_seeing(self, watch, *active, in_use="group-1", opened=None):
        """The chat is on screen from opened (now, unless given) and stays."""
        opened = self.step / 10 if opened is None else opened
        self.show(*active, in_use=in_use)
        closed = self.run_for(watch, 5)
        self.assertIsNotNone(closed)
        self.assertGreaterEqual(closed - opened, orca_tab.DWELL_SEC)
        self.assertLessEqual(closed - opened, orca_tab.DWELL_SEC + orca_tab.READ_GAP_SEC + orca_tab.CHECK_SEC + 0.1)

    @contextmanager
    def way(self, windows):
        """The Windows way, or the macOS and Linux way, from a fresh start."""
        with self.subTest(windows=windows), patch.object(orca_tab, "FRONT_FIRST", windows):
            self.front, self.step = True, 0
            yield

    def test_seeing_the_chat_from_a_tab_that_is_not_a_chat_closes(self):
        for windows in (True, False):
            with self.way(windows):
                for tab_id in ("terminal-1", "editor-1", "browser-1", "room-1"):
                    with self.subTest(tab=tab_id):
                        self.assert_closes_on_seeing(self.watch(tab_id), orca_tab.TAB + "chat-a")

    def test_seeing_the_chat_from_a_split_screen_on_a_terminal_and_another_chat_closes(self):
        for windows in (True, False):
            with self.way(windows):
                watch = self.watch("terminal-1", orca_tab.TAB + "chat-b")
                self.assert_closes_on_seeing(watch, orca_tab.TAB + "chat-a", orca_tab.TAB + "chat-b")

    def test_seeing_the_chat_from_orcas_settings_closes(self):
        """Going between the settings and the chat's tab writes only active-view.json, never the record."""
        for windows in (True, False):
            with self.way(windows):
                watch = self.watch(orca_tab.TAB + "chat-a")  # Already on screen when the popup appeared.
                show_view(self.folder, "settings")
                self.assertIsNone(self.run_for(watch, 3))
                opened = self.step / 10
                show_view(self.folder, "terminal")
                closed = self.run_for(watch, 5)
                self.assertIsNotNone(closed)
                self.assertGreaterEqual(closed - opened, orca_tab.DWELL_SEC)

    def test_a_view_not_known_is_not_having_been_elsewhere(self):
        for windows in (True, False):
            with self.way(windows):
                for view in ("activity", "somethingnew"):
                    with self.subTest(view=view):
                        watch = self.watch(orca_tab.TAB + "chat-a")  # Already on screen when the popup appeared.
                        for shown in (view, "terminal"):
                            show_view(self.folder, shown)
                            self.assertIsNone(self.run_for(watch, 3))

    def test_seeing_the_chat_from_another_chat_closes(self):
        for windows in (True, False):
            with self.way(windows):
                self.assert_closes_on_seeing(self.watch(orca_tab.TAB + "chat-b"), orca_tab.TAB + "chat-a")

    def test_the_chat_opened_beside_a_terminal_closes_while_the_terminal_is_in_use(self):
        """The chat that asked is opened in another group, then the user goes back to typing in the terminal: the
        chat is still on screen."""
        for windows in (True, False):
            with self.way(windows):
                for start in (("terminal-1",), (orca_tab.TAB + "chat-b",), ("terminal-1", orca_tab.TAB + "chat-b")):
                    with self.subTest(start=start):
                        watch = self.watch(*start)
                        opened = self.step / 10
                        self.show("terminal-1", orca_tab.TAB + "chat-a", in_use="group-2")
                        self.assertIsNone(self.run_for(watch, 0.2))
                        self.assert_closes_on_seeing(watch, "terminal-1", orca_tab.TAB + "chat-a", opened=opened)

    def test_back_from_another_app_to_the_chat_closes(self):
        for windows in (True, False):
            with self.way(windows):
                for start in ("terminal-1", orca_tab.TAB + "chat-a"):  # Orca showed a terminal, or already the chat.
                    with self.subTest(start=start):
                        self.front = False
                        watch = self.watch(start)
                        self.assertIsNone(self.run_for(watch, 3))
                        self.front = True
                        self.show(orca_tab.TAB + "chat-a")
                        back = self.step / 10
                        closed = self.run_for(watch, 15)
                        self.assertIsNotNone(closed)
                        self.assertLessEqual(closed - back,
                                             orca_tab.BEHIND_SEC + orca_tab.DWELL_SEC + orca_tab.READ_GAP_SEC + 0.2)

    def test_the_chat_already_on_screen_stays(self):
        for windows in (True, False):
            with self.way(windows):
                for active, in_use in (((orca_tab.TAB + "chat-a",), "group-1"),
                                       (("terminal-1", orca_tab.TAB + "chat-a"), "group-1"),
                                       ((orca_tab.TAB + "chat-a", "settings-1"), "group-1")):
                    with self.subTest(active=active):
                        watch = self.watch(*active, in_use=in_use)
                        self.show(*active, in_use=in_use)  # Written again, as a late write would be.
                        self.assertIsNone(self.run_for(watch, 10))

    def test_a_screen_not_known_stays(self):
        for windows in (True, False):
            with self.way(windows):
                for start in (("settings-1",), ("terminal-1", "settings-1"), ("terminal-9",)):
                    with self.subTest(start=start):
                        watch = self.watch(*start)
                        self.assertIsNone(self.run_for(watch, 5))
                        self.show(orca_tab.TAB + "chat-a")  # Not knowing was not being elsewhere.
                        self.assertIsNone(self.run_for(watch, 5))
                with self.subTest(start="a record that can't be read"):
                    db = Path(self.folder, "profiles", "default", "profile-state.db")
                    db.write_bytes(b"not a database")
                    watch = orca_tab.Watch(CHAT_A, lambda: self.front, self.folder)
                    self.assertIsNone(self.run_for(watch, 5))
                    db.unlink()
                    self.show(orca_tab.TAB + "chat-a")
                    self.assertIsNone(self.run_for(watch, 5))

    def test_the_front_window_not_known_never_closes(self):
        """Linux on Wayland: the front window can't be told."""
        for windows in (True, False):
            with self.way(windows):
                self.front = None
                for start in ("terminal-1", orca_tab.TAB + "chat-b"):
                    with self.subTest(start=start):
                        watch = self.watch(start)
                        self.show(orca_tab.TAB + "chat-a")
                        self.assertIsNone(self.run_for(watch, 15))

    def test_passing_through_the_chat_stays(self):
        for windows in (True, False):
            with self.way(windows):
                for start in ("terminal-1", "editor-1", orca_tab.TAB + "chat-b"):
                    with self.subTest(start=start):
                        watch = self.watch(start)
                        self.show(orca_tab.TAB + "chat-a")
                        self.assertIsNone(self.run_for(watch, orca_tab.DWELL_SEC - 0.2))
                        self.show(start)
                        self.assertIsNone(self.run_for(watch, 5))


    def room(self, member):
        """What shows a room member's question, with orchestration.db in place."""
        make_rooms(self.folder)
        return orca_tab.asker(member, folder=self.folder)

    def test_seeing_the_room_or_the_thread_from_another_tab_closes(self):
        for windows in (True, False):
            with self.way(windows):
                for member, start, target in ((MEMBER, "terminal-1", "room-tab"), (MEMBER, "thread-tab", "room-tab"),
                                              (MEMBER, orca_tab.TAB + "chat-b", "room-tab"),
                                              (THREAD_MEMBER, "room-tab", "thread-tab"),
                                              (THREAD_MEMBER, "other-thread-tab", "thread-tab"),
                                              (THREAD_MEMBER, "editor-1", "thread-tab")):
                    with self.subTest(member=member, start=start):
                        watch = self.watch(start, places=self.room(member))
                        self.assert_closes_on_seeing(watch, target)
                with self.subTest("beside a terminal in use"):
                    watch = self.watch("terminal-1", places=self.room(MEMBER))
                    self.assert_closes_on_seeing(watch, "terminal-1", "room-tab", in_use="group-1")

    def test_another_thread_of_the_same_room_does_not_close(self):
        for windows in (True, False):
            with self.way(windows):
                for member, target in ((MEMBER, "thread-tab"), (THREAD_MEMBER, "other-thread-tab"),
                                       (THREAD_MEMBER, "room-tab")):
                    with self.subTest(member=member, target=target):
                        watch = self.watch("terminal-1", places=self.room(member))
                        self.show(target)
                        self.assertIsNone(self.run_for(watch, 5))

    def test_back_from_another_app_to_the_room_or_the_terminal_closes(self):
        for windows in (True, False):
            with self.way(windows):
                for name, places, start, target in (
                        ("room", lambda: self.room(MEMBER), "terminal-1", "room-tab"),
                        ("room already on screen", lambda: self.room(MEMBER), "room-tab", "room-tab"),
                        ("thread", lambda: self.room(THREAD_MEMBER), "room-tab", "thread-tab"),
                        ("terminal", lambda: orca_tab.asker("", TERM), TERM2, TERM),
                        ("terminal already on screen", lambda: orca_tab.asker("", TERM), TERM, TERM)):
                    with self.subTest(name):
                        self.front = False
                        watch = self.watch(start, places=places())
                        self.assertIsNone(self.run_for(watch, 3))
                        self.front = True
                        self.show(target)
                        back = self.step / 10
                        closed = self.run_for(watch, 15)
                        self.assertIsNotNone(closed)
                        self.assertLessEqual(closed - back,
                                             orca_tab.BEHIND_SEC + orca_tab.DWELL_SEC + orca_tab.READ_GAP_SEC + 0.2)

    def test_seeing_the_terminal_from_another_tab_closes(self):
        for windows in (True, False):
            with self.way(windows):
                for start in (TERM2, "terminal-1", orca_tab.TAB + "chat-b", "room-tab", (TERM2, "editor-1")):
                    with self.subTest(start=start):
                        start = start if isinstance(start, tuple) else (start,)
                        watch = self.watch(*start, places=orca_tab.asker("", TERM))
                        self.assert_closes_on_seeing(watch, TERM)

    def test_a_room_or_a_terminal_already_on_screen_stays(self):
        for windows in (True, False):
            with self.way(windows):
                for name, places, active in (("room", lambda: self.room(MEMBER), ("room-tab",)),
                                             ("thread", lambda: self.room(THREAD_MEMBER), ("terminal-1", "thread-tab")),
                                             ("terminal", lambda: orca_tab.asker("", TERM), (TERM,)),
                                             ("terminal beside a chat", lambda: orca_tab.asker("", TERM),
                                              (orca_tab.TAB + "chat-b", TERM))):
                    with self.subTest(name):
                        watch = self.watch(*active, places=places())
                        self.show(*active)  # Written again, as a late write would be.
                        self.assertIsNone(self.run_for(watch, 10))

    def test_a_room_not_known_is_never_elsewhere_in_orca(self):
        """The room can't be found: another tab is not surely elsewhere, so seeing the member's own chat later does
        not close; after another app, it does."""
        for windows in (True, False):
            with self.way(windows):
                Path(self.folder, "orchestration.db").unlink(missing_ok=True)
                places = orca_tab.asker(MEMBER, folder=self.folder)
                self.assertIn(orca_tab.NOT_KNOWN, places)
                watch = self.watch("terminal-1", places=places)
                self.show("room-tab")
                self.assertIsNone(self.run_for(watch, 3))
                self.show(orca_tab.TAB + MEMBER)
                self.assertIsNone(self.run_for(watch, 5))
                self.front = False
                self.assertIsNone(self.run_for(watch, 3))
                self.front = True
                self.assertIsNotNone(self.run_for(watch, 15))

    def test_a_chat_or_terminal_of_the_floating_panel_never_closes(self):
        for windows in (True, False):
            with self.way(windows):
                for places in (orca_tab.asker(FLOAT_CHAT), orca_tab.asker("", FLOAT_TERM)):
                    with self.subTest(places=places):
                        watch = self.watch(orca_tab.TAB + "chat-b", places=places)
                        self.front = False
                        self.assertIsNone(self.run_for(watch, 3))
                        self.front = True
                        self.show(orca_tab.TAB + "chat-a")
                        self.assertIsNone(self.run_for(watch, 5))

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
        self.elsewhere = "code.exe" if os.name == "nt" else "code"
        self.away_until = None  # Until then another app is in front: the user comes back to Orca with the popup open.
        self.config = ask_config.default_values() | {"ATTACH_DIR": str(self.base / "attach"), "WAIT_SEC": 30}
        self.opened = []
        self.handles, self.shown_terminals = {}, []  # `orca terminal show`: each handle's tab id, and the handles asked.
        for target, name, value in (
            (ask_config, "LIVE", self.base / "live"), (ask_config, "HISTORY", self.base / "history"),
            (ask_config, "LAST_CALL", self.base / "lastcall"), (ask_popup, "LOG", str(self.log)),
            (ask_popup.lifecycle, "inactive", lambda: False), (ask_popup, "idle_sec", lambda: 0),
            (ask_popup, "front_exe", self.front_now), (ask_popup, "away_supported", lambda: False),
            (ask_popup, "open_chat", lambda *args: self.opened.append(args) or ""),
            (ask_popup, "terminal_tab", lambda handle: self.shown_terminals.append(handle) or self.handles.get(handle, "")),
            (ask_config, "load", lambda: (self.config, None)),
        ):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        ask_config.LIVE.mkdir()
        env = patch.dict(os.environ, {"ORCA_USER_DATA_PATH": str(self.orca), "ORCA_AGENT_SESSION_ID": "chat-a"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ORCA_TAB_ID", None)  # Run inside an Orca terminal, the tests' own tab would count.

    def front_now(self):
        return self.elsewhere if self.away_until is not None and time.monotonic() < self.away_until else self.front

    def hook(self, mode, data, window=FakeWindow, come_back=False):
        """Runs ask_popup.py the way Claude Code, the worker and OpenCode do. Returns (code, stdout, stderr, seconds).
        come_back: the question arrives while another app is in front, and the user is back in Orca 0.3 s later."""
        data = {"session_id": "s-" + uuid4().hex, "cwd": "", **data}
        out, err = io.StringIO(), io.StringIO()
        start = time.monotonic()
        self.away_until = start + 0.3 if come_back else None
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
        self.assert_closed_without_answer(self.hook("pre", self.PRE, come_back=True))

    def test_claude_code_reply_question_closes_on_its_chat(self):
        make_record(self.orca, "chat-a")
        self.assert_closed_without_answer(self.hook("stop", self.STOP, come_back=True))

    def test_other_agents_read_only_popup_closes_on_its_chat(self):
        make_record(self.orca, "chat-a")
        self.assert_closed_without_answer(self.hook("ask", self.OTHER, come_back=True))

    def test_opencode_popup_closes_on_its_chat(self):
        make_record(self.orca, "chat-a")
        self.assert_closed_without_answer(self.hook("ask", self.OPENCODE, come_back=True))

    def test_folded_popup_closes_on_its_chat(self):
        make_record(self.orca, "chat-a")
        sid = "s-" + uuid4().hex
        original = FakeWindow.__init__

        def fold(window, *args, **kwargs):  # The window folds itself into its icon as it starts.
            original(window, *args, **kwargs)
            live.path(sid, "min").write_text("0", encoding="utf-8")
        with patch.object(FakeWindow, "__init__", fold):
            self.assert_closed_without_answer(self.hook("pre", {**self.PRE, "session_id": sid}, come_back=True))
        self.assertFalse(live.path(sid, "min").exists())

    def test_answer_in_the_app_goes_to_the_terminal_of_a_hook_without_a_chat(self):
        self.front, self.config["FOCUS_APP"] = self.elsewhere, "Orca"
        ask = {**PopupTests.OTHER, "chat": ""}
        for mode, data, chat, handle, terminal in (
                ("pre", self.PRE, "", "term_1", "term_1"), ("stop", self.STOP, "", "term_1", "term_1"),
                ("pre", self.PRE, "", None, ""), ("pre", self.PRE, "chat-a", "structworker_1", ""),
                ("ask", ask, "", "term_worker", ""), ("ask", {**ask, "terminal": "term_2"}, "", "term_worker", "term_2")):
            with self.subTest(mode=mode, chat=chat, handle=handle), \
                    patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": chat, "ORCA_TERMINAL_HANDLE": handle or ""}), \
                    patch.object(ask_popup, "run_ui", lambda *args, **kwargs: {"skip": True}):
                if handle is None:
                    del os.environ["ORCA_TERMINAL_HANDLE"]
                self.opened.clear()
                self.assertEqual(self.hook(mode, data)[0], 0)
                self.assertEqual([(args[0], args[2]) for args in self.opened], [(chat, terminal)])
                # The panel's list goes to the same place: the worker gives this entry to "chat" as it is.
                entry = json.loads(max(ask_config.HISTORY.glob("*.json")).read_text(encoding="utf-8"))
                self.assertEqual(entry["terminal"], terminal)
                plugin_bridge.chat(entry)
                self.assertEqual(self.opened[1], self.opened[0])

    def test_answer_in_the_app_opens_the_chat_with_orcas_linux_name_picked(self):
        # The app picker lists running programs, and Orca's on Linux is orca-ide.
        self.front, self.config["FOCUS_APP"] = self.elsewhere, "orca-ide"
        with patch.object(ask_popup, "run_ui", lambda *args, **kwargs: {"skip": True}):
            self.assertEqual(self.hook("pre", self.PRE)[0], 0)
        self.assertEqual(len(self.opened), 1)

    def test_answer_in_the_app_says_when_the_terminal_is_closed(self):
        self.front, self.config["FOCUS_APP"], self.config["LANGUAGE"] = self.elsewhere, "Orca", "ko"
        closed = ask_config.LABELS["ko"]["terminal_closed"]
        for why, told in ((closed, True), ("", False), ("orca terminal exit 1", False)):
            with self.subTest(why=why):
                shown = []

                def window(spec, *args, **kwargs):
                    # What is shown, and whether the question's own popup was still listed as open then.
                    shown.append((spec, list(ask_config.LIVE.glob("*.json"))))
                    return {"skip": True, "draft": "half typed"}
                with patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": "", "ORCA_TERMINAL_HANDLE": "term_1"}), \
                        patch.object(ask_popup, "open_chat", lambda *args: why), \
                        patch.object(ask_popup, "run_ui", window):
                    self.assertEqual(self.hook("pre", self.PRE)[0], 0)
                self.assertEqual(len(shown), 2 if told else 1)
                entry = json.loads(max(ask_config.HISTORY.glob("*.json")).read_text(encoding="utf-8"))
                self.assertEqual(entry["draft"], "half typed")
                if told:
                    spec, still_open = shown[1]
                    self.assertEqual((spec["mode"], spec["view"], spec["text"], spec["focus_app"]),
                                     ("text", True, closed, ""))
                    self.assertEqual(spec["labels"]["skip"], ask_config.LABELS["ko"]["close"])
                    self.assertIn(ask_config.LABELS["ko"]["not_opened"], spec["title"])
                    self.assertEqual(still_open, [])

    def test_mac_and_linux_front_names(self):
        for front in ("orca", "Orca.exe".lower()):
            with self.subTest(front=front):
                self.front = front
                self.assertTrue(ask_popup.orca_in_front())
        for front in ("", "code.exe", "orca-helper", "notorca"):
            with self.subTest(front=front):
                self.front = front
                self.assertFalse(ask_popup.orca_in_front())

    def assert_stays(self, mode, data, before=None, come_back=False):
        result = self.hook(mode, data, ShortWindow, come_back) if before is None else before()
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

    def test_a_chat_already_open_does_not_close(self):
        """Orca's front window couldn't be told as the popup appeared, then Orca is in front on the chat that asked:
        the user was never seen elsewhere, so this is not coming back."""
        make_record(self.orca, "chat-a")
        self.elsewhere = ""
        self.assert_stays("pre", self.PRE, come_back=True)

    def test_a_question_just_as_the_user_is_back_from_the_settings_closes(self):
        """Orca writes the change of view a moment after it: the question still finds "settings", the open popup the
        chat. An answer started in it keeps it."""
        make_record(self.orca, "chat-a")
        for marker in ("", "typing"):
            with self.subTest(marker=marker):
                sid = "s-" + uuid4().hex
                original = ShortWindow.__init__
                show_view(self.orca, "settings")

                def back(window, *args, **kwargs):
                    original(window, *args, **kwargs)
                    show_view(self.orca, "terminal")
                    if marker:
                        live.path(sid, marker).write_text("1", encoding="utf-8")
                with patch.object(ShortWindow, "__init__", back):
                    if marker:
                        self.assert_stays("pre", {**self.PRE, "session_id": sid})
                    else:
                        self.assert_closed_without_answer(self.hook("pre", {**self.PRE, "session_id": sid}, ShortWindow))
                self.log.unlink()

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
                    self.assert_stays("pre", {**self.PRE, "session_id": sid}, come_back=True)

    def test_an_answer_started_while_the_front_window_is_asked_keeps_the_popup(self):
        make_record(self.orca, "chat-a")
        sid = "s-" + uuid4().hex

        def back(watch, now=None):  # Asking for the front window can take seconds on macOS and Linux.
            live.path(sid, "typing").write_text("1", encoding="utf-8")
            return True
        with patch.object(orca_tab.Watch, "back", back):
            self.assert_stays("pre", {**self.PRE, "session_id": sid}, come_back=True)

    def test_an_answer_sent_while_the_front_window_is_asked_is_kept(self):
        make_record(self.orca, "chat-a")
        results = []

        class Window(ShortWindow):
            def __init__(window, command, *args, **kwargs):
                super().__init__()
                results.append(Path(command[-1]))

        def back(watch, now=None):  # Sent, and the window not yet gone, before the typing marker was written.
            results[-1].write_text(json.dumps({"answers": {"Keep the old file?": "Yes"}}), encoding="utf-8")
            return True
        with patch.object(orca_tab.Watch, "back", back):
            code, out, err, seconds = self.hook("pre", self.PRE, Window, come_back=True)
        self.assertFalse(self.closed_here(), self.log.read_text(encoding="utf-8"))
        self.assertEqual(code, 0)
        self.assertIn("Yes", out)

    def test_an_answer_written_as_the_popup_is_closed_is_read(self):
        # Written after the last look for a result, before the window is gone; whole, or cut short by the kill.
        for written, sent in ((json.dumps({"answers": {"Keep the old file?": "Yes"}}), True), ('{"answers": ', False)):
            with self.subTest(sent=sent):
                make_record(self.orca, "chat-a")

                class Window(ShortWindow):
                    def __init__(window, command, *args, **kwargs):
                        super().__init__()
                        window.result = Path(command[-1])

                    def kill(window):
                        window.result.write_text(written, encoding="utf-8")
                        super().kill()
                code, out, err, seconds = self.hook("pre", self.PRE, Window, come_back=True)
                self.assertEqual(code, 0, err)
                self.assertEqual("Yes" in out and "answers" in out, sent, out)
                self.assertEqual(self.log.exists() and self.closed_here(), not sent)
                self.log.unlink(missing_ok=True)

    def test_no_record_or_no_chat_does_not_close(self):
        self.assert_stays("pre", self.PRE, come_back=True)  # No record at all.
        make_record(self.orca, "chat-a", parts={key("unifiedTabs", BOT): "changed"})
        self.assert_stays("pre", self.PRE, come_back=True)
        make_record(self.orca, "chat-a")
        with patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": ""}):
            self.assert_stays("pre", self.PRE, come_back=True)  # A Claude Code outside Orca's chats.
        self.assert_stays("ask", {**self.OTHER, "chat": "", "terminal": "pty-1"}, come_back=True)  # An agent in a terminal.

    def test_a_record_of_another_shape_keeps_the_popup(self):
        for parts in ({key("activeWorktreeId"): {"id": "x"}}, {key("activeWorkspaceKey"): ["x"]}):
            with self.subTest(parts=parts):
                make_record(self.orca, "chat-a", parts=parts)
                self.assert_stays("pre", self.PRE, come_back=True)

    def test_settings_and_preview_never_watch(self):
        make_record(self.orca, "chat-a")
        with patch.object(orca_tab, "Watch", side_effect=AssertionError("watched")), \
                patch.object(ask_popup.subprocess, "Popen", ShortWindow), \
                patch.object(ask_popup, "mode", "settings", create=True):
            self.assertEqual(plugin_bridge.preview({}), {})
            # The settings window and its test popup run without a session or a list entry.
            spec = ask_popup.popup_spec(self.config, {"mode": "questions", "test": True, "questions": [
                {"question": "Test?", "options": [{"label": "A"}]}]}, "Ask Me", "#ffd23f", away=False)
            self.assertIsNone(ask_popup.run_ui({**spec, "places": [["chat", "chat-a"]]}))


class OtherChatTests(unittest.TestCase):
    """Orca in front: the switch alone decides, and a question from a chat other than the open one still pops up. Each
    test asks each kind once: a Claude Code question, a reply that ends in a question, another agent's and OpenCode's."""
    setUp, hook, front_now = PopupTests.setUp, PopupTests.hook, PopupTests.front_now
    KINDS = (("pre", PopupTests.PRE), ("stop", PopupTests.STOP), ("ask", PopupTests.OTHER), ("ask", PopupTests.OPENCODE))

    def shown(self, chat="chat-a", terminal=""):
        started = []

        class Window(FakeWindow):
            life = 0.2

            def __init__(window, *args, **kwargs):
                started.append(1)
                FakeWindow.__init__(window, *args, **kwargs)
        result = []
        for mode, data in self.KINDS:
            started.clear()
            data = {**data, "chat": chat, "terminal": terminal} if mode == "ask" else data
            with patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": chat}):
                self.assertEqual(self.hook(mode, data, Window)[0], 0)
            result.append(bool(started))
        return result

    def test_a_question_from_another_chat_pops_up(self):
        make_record(self.orca, "chat-b")
        self.assertEqual(self.shown(), [True] * 4)

    def test_a_question_from_the_chat_open_stays(self):
        make_record(self.orca, "chat-a")
        self.assertEqual(self.shown(), [False] * 4)

    NOT_CHATS = [{"id": "terminal-1", "entityId": "pty-1", "contentType": "terminal"},
                 {"id": "editor-1", "entityId": "C:/work/repo/a.txt", "contentType": "editor"},
                 {"id": "browser-1", "entityId": "page-1", "contentType": "browser"}]

    def on_screen(self, *active, tabs=(), **parts):
        """A record whose groups show these tabs (one group each, all on screen) and the given parts."""
        make_record(self.orca, "chat-b", parts={
            key("activeGroupIdByWorktree", BOT): "group-1",
            key("tabGroups", BOT): [{"id": f"group-{n}", "activeTabId": tab_id} for n, tab_id in enumerate(active, 1)],
            key("unifiedTabs", BOT): [tab("chat-a"), tab("chat-b"), *self.NOT_CHATS, *tabs],
            **{key(name, BOT): value for name, value in parts.items()}})

    def test_a_tab_that_is_not_a_chat_pops_up(self):
        for tab_id in ("terminal-1", "editor-1", "browser-1"):
            with self.subTest(tab=tab_id):
                self.on_screen(tab_id)
                self.assertEqual(self.shown(), [True] * 4)
        with self.subTest(tab="no layout, one group"):
            self.on_screen("terminal-1", tabGroupLayouts=None)
            self.assertEqual(self.shown(), [True] * 4)

    def test_no_record_or_one_not_known_stays(self):
        self.assertEqual(self.shown(), [False] * 4)  # No record.
        Path(self.orca, "profiles", "default").mkdir(parents=True)
        Path(self.orca, "profiles", "default", "profile-state.db").write_bytes(b"not a database")
        self.assertEqual(self.shown(), [False] * 4)  # A record that can't be read.
        Path(self.orca, "profiles", "default", "profile-state.db").unlink()
        for what, active, parts in (
                ("tabs of another shape", ("terminal-1",), {"unifiedTabs": "changed"}),
                ("groups of another shape", ("terminal-1",), {"tabGroups": {"group-1": "terminal-1"}}),
                ("a tab of a kind not known", ("settings-1",), {}),
                ("a tab not in the list", ("terminal-9",), {}),
                ("a group with no tab", (None,), {}),
                ("no layout, two groups", ("terminal-1", "editor-1"), {"tabGroupLayouts": None}),
                ("a layout of another shape", ("terminal-1",), {"tabGroupLayouts": ["group-1"]}),
                ("a layout without a group", ("terminal-1", "editor-1"), {"tabGroupLayouts": layout("group-1")}),
                ("a layout with a group not known", ("terminal-1",), {"tabGroupLayouts": layout("group-1", "group-7")}),
                ("the group in use not known", ("terminal-1",), {"activeGroupIdByWorktree": "group-7"})):
            with self.subTest(what=what):
                self.on_screen(*active, tabs=[{"id": "settings-1", "entityId": "x", "contentType": "settings"}], **parts)
                self.assertEqual(self.shown(), [False] * 4)
        with self.subTest(what="a layout that is not JSON"):
            db = make_record(self.orca, "chat-b", parts={key("tabGroups", BOT): [{"id": "group-1", "activeTabId": "terminal-1"}]})
            connection = sqlite3.connect(db)
            try:
                connection.execute("UPDATE profile_state_document_parts SET payload = '{' WHERE part_key = ?",
                                   (key("tabGroupLayouts", BOT),))
                connection.commit()
            finally:
                connection.close()
            self.assertEqual(self.shown(), [False] * 4)
            self.assertEqual(orca_tab.active_place(orca_tab.session(db)), ("terminal", "terminal-1"))  # Still read.

    def test_no_chat_id_or_a_group_room_stays_on_a_tab_that_is_not_a_chat(self):
        self.on_screen("terminal-1")
        self.assertEqual(self.shown("", "pty-1"), [False] * 4)  # An agent in a terminal.
        self.assertEqual(self.shown(orca_tab.GROUP_CHAT + "x"), [False] * 4)
        self.on_screen("room-1", tabs=[{"id": "room-1", "entityId": orca_tab.GROUP_CHAT + "x", "contentType": "room"}])
        self.assertEqual(self.shown(orca_tab.GROUP_CHAT + "x"), [False] * 4)  # The room itself is open.
        self.assertEqual(self.shown(), [True] * 4)  # A chat's question while a room is open.
        self.config["ORCA_OTHER_CHATS"] = False
        self.on_screen("terminal-1")
        self.assertEqual(self.shown(), [False] * 4)

    def test_the_chat_that_asked_on_either_side_of_a_split_screen_stays(self):
        self.on_screen(orca_tab.TAB + "chat-b", orca_tab.TAB + "chat-a")  # In the group not in use.
        self.assertEqual(self.shown(), [False] * 4)
        self.on_screen("terminal-1", orca_tab.TAB + "chat-a")
        self.assertEqual(self.shown(), [False] * 4)
        self.on_screen(orca_tab.TAB + "chat-a", "editor-1", tabGroupLayouts={
            "type": "split", "direction": "vertical", "ratio": 0.3,
            "first": {"type": "group", "groupId": "group-1"}, "second": {"type": "group", "groupId": "group-2"}})
        self.assertEqual(self.shown(), [False] * 4)
        self.on_screen(orca_tab.TAB + "chat-b", "terminal-1")  # Neither side is the chat that asked.
        self.assertEqual(self.shown(), [True] * 4)

    def test_no_chat_id_or_a_group_room_stays(self):
        make_record(self.orca, "chat-b")
        self.assertEqual(self.shown("", "pty-1"), [False] * 4)  # An agent in a terminal.
        self.assertEqual(self.shown(orca_tab.GROUP_CHAT + "x"), [False] * 4)

    def test_the_switch_off_keeps_every_question_in_orca(self):
        self.config["ORCA_OTHER_CHATS"] = False
        make_record(self.orca, "chat-b")
        self.assertEqual(self.shown(), [False] * 4)

    def test_orca_on_an_older_list_changes_nothing(self):
        self.config["SKIP_FRONT"] = [self.front, "Code.exe"]  # As a list saved before Orca was taken off it.
        make_record(self.orca, "chat-b")
        self.assertEqual(self.shown(), [True] * 4)
        make_record(self.orca, "chat-a")
        self.assertEqual(self.shown(), [False] * 4)

    def test_another_app_in_front_goes_by_the_list(self):
        make_record(self.orca, "chat-b")
        self.front = self.elsewhere
        self.assertEqual(self.shown(), [True] * 4)  # Not on the list.
        self.config["SKIP_FRONT"] = [self.front]
        self.assertEqual(self.shown(), [False] * 4)
        self.config["ORCA_OTHER_CHATS"] = False  # The switch is for Orca only.
        self.config["SKIP_FRONT"] = []
        self.assertEqual(self.shown(), [True] * 4)


class RoomRecordTests(unittest.TestCase):
    """Which room or thread a member chat is in, from orchestration.db (orca_tab.room_of), and what shows the one
    that asked (orca_tab.asker)."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="orca_rooms_"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def test_a_member_of_the_room_or_of_a_thread(self):
        make_rooms(self.folder)
        self.assertEqual(orca_tab.room_of(MEMBER, self.folder), ROOM)
        self.assertEqual(orca_tab.room_of(THREAD_MEMBER, self.folder), THREAD)
        self.assertEqual(orca_tab.member_of(THREAD_MEMBER, self.folder), (THREAD, "bot-2"))  # Opens the room with it.
        self.assertEqual(orca_tab.asker(MEMBER, folder=self.folder), {("chat", MEMBER), ("room", ROOM)})
        self.assertEqual(orca_tab.asker("orca_session_id:" + THREAD_MEMBER, folder=self.folder),
                         {("chat", THREAD_MEMBER), ("room", THREAD)})
        with patch.dict(os.environ, {"ORCA_USER_DATA_PATH": str(self.folder)}):  # Orca's data folder by default.
            self.assertEqual(orca_tab.asker(MEMBER), {("chat", MEMBER), ("room", ROOM)})

    def test_a_chat_a_terminal_or_neither(self):
        with patch.object(orca_tab, "room_of", side_effect=AssertionError("read")):  # Only a room member reads.
            self.assertEqual(orca_tab.asker("chat-a"), {("chat", "chat-a")})
            self.assertEqual(orca_tab.asker("chat-a", TERM), {("chat", "chat-a")})  # The chat comes first.
            self.assertEqual(orca_tab.asker("", TERM), {("terminal", TERM)})
            self.assertEqual(orca_tab.asker("orca_session_id:", TERM), {("terminal", TERM)})
            for chat, tab_id in (("", ""), (None, None), ("", 7), (7, "")):
                with self.subTest(chat=chat, tab=tab_id):
                    self.assertEqual(orca_tab.asker(chat, tab_id), frozenset())

    def test_no_room_record_is_not_known(self):
        db = Path(self.folder, "orchestration.db")

        def no_table():
            connection = sqlite3.connect(db)
            connection.execute("CREATE TABLE other (id TEXT)")  # An older Orca.
            connection.commit()
            connection.close()
        room = ROOMS[0]
        cases = {
            "no file": lambda: None,
            "no table": no_table,
            "not a database": lambda: db.write_bytes(b"not sqlite at all" * 100),
            "a record that is not JSON": lambda: make_rooms(self.folder, raw=["{oops", json.dumps(ROOMS[1])]),
            "a record nested too deep": lambda: make_rooms(self.folder, raw=["[" * 100000]),
            "a record that is a list": lambda: make_rooms(self.folder, raw=[json.dumps(ROOMS)]),
            "no room id": lambda: make_rooms(self.folder, [{**room, "id": 7}]),
            "members not a list": lambda: make_rooms(self.folder, [{**room, "members": {"a": MEMBER}}]),
            "no members": lambda: make_rooms(self.folder, [{k: v for k, v in room.items() if k != "members"}]),
            "a member not an object": lambda: make_rooms(self.folder, [{**room, "members": [MEMBER]}]),
            "threads not a list": lambda: make_rooms(self.folder, [{**room, "threads": {THREAD: []}}]),
            "a thread not an object": lambda: make_rooms(self.folder, [{**room, "threads": [THREAD]}]),
            "a thread's members not a list": lambda: make_rooms(self.folder, [{**room, "threads": [
                {"id": THREAD, "members": MEMBER}]}]),
            "the chat in no room": lambda: make_rooms(self.folder, [ROOMS[1]]),
            "the chat in two rooms": lambda: make_rooms(self.folder, [room, {**ROOMS[1], "members": [{"sessionId": MEMBER}]}]),
            "the chat in the room and a thread": lambda: make_rooms(self.folder, [{**room, "threads": [
                {"id": THREAD, "members": [{"sessionId": MEMBER}]}]}]),
            "the chat twice in the room": lambda: make_rooms(self.folder, [{**room, "members": [{"sessionId": MEMBER}] * 2}]),
        }
        for name, make in cases.items():
            with self.subTest(name):
                db.unlink(missing_ok=True)
                make()
                self.assertIsNone(orca_tab.room_of(MEMBER, self.folder))
                self.assertEqual(orca_tab.asker(MEMBER, folder=self.folder), {("chat", MEMBER), orca_tab.NOT_KNOWN})
        self.assertIsNone(orca_tab.room_of(MEMBER, "bad\0folder"))

    def test_a_group_of_another_shape_leaves_the_other_rooms_known(self):
        broken = {**ROOMS[1], "id": "room-broken"}
        for name, raw in (("members null", json.dumps({**broken, "members": None})), ("not JSON", "{oops"),
                          ("a list", "[]"), ("threads not a list", json.dumps({**broken, "threads": 7})),
                          ("a broken thread after the chat", json.dumps(
                              {**broken, "members": [{"sessionId": MEMBER}], "threads": [{"id": "t"}]}))):
            with self.subTest(name):
                make_rooms(self.folder, raw=[raw, *map(json.dumps, ROOMS)])
                self.assertEqual(orca_tab.room_of(MEMBER, self.folder), ROOM)
                self.assertEqual(orca_tab.room_of(THREAD_MEMBER, self.folder), THREAD)

    def test_orca_writing_does_not_stop_the_read(self):
        db = make_rooms(self.folder, wal=True)
        orca = sqlite3.connect(db, timeout=0, isolation_level=None)  # Orca keeps its file open in WAL mode.
        try:
            orca.execute("BEGIN IMMEDIATE")  # Orca is in the middle of a write.
            orca.execute("UPDATE bot_groups SET record = record")
            self.assertEqual(orca_tab.room_of(MEMBER, self.folder), ROOM)
            orca.execute("COMMIT")
            orca.execute("BEGIN IMMEDIATE")  # Would fail at once if the read had left a lock behind.
            orca.execute("COMMIT")
        finally:
            orca.close()

    def test_a_locked_file_is_not_known_at_once(self):
        db = make_rooms(self.folder)
        orca = sqlite3.connect(db, timeout=0, isolation_level=None)
        try:
            orca.execute("BEGIN EXCLUSIVE")
            started = time.monotonic()
            self.assertIsNone(orca_tab.room_of(MEMBER, self.folder))
            self.assertLess(time.monotonic() - started, 2)  # Waits at most about 0.25 s.
            orca.execute("ROLLBACK")
        finally:
            orca.close()
        self.assertEqual(orca_tab.room_of(MEMBER, self.folder), ROOM)


class FloatingTests(unittest.TestCase):
    """A chat or a terminal that is a tab of the floating panel may be open over any screen: not known."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="orca_floating_"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def test_the_floating_panel_is_not_known(self):
        make_record(self.folder, "chat-b")
        self.assertIsNone(orca_tab.on_screen(orca_tab.asker(FLOAT_CHAT), self.folder))
        self.assertIsNone(orca_tab.on_screen(orca_tab.asker("", FLOAT_TERM), self.folder))
        self.assertIs(orca_tab.on_screen(CHAT_A, self.folder), False)  # Not in the panel: as before.
        self.assertIs(orca_tab.on_screen(orca_tab.asker("", TERM), self.folder), False)
        self.assertIs(orca_tab.on_screen(orca_tab.asker("chat-b"), self.folder), True)

    def test_a_floating_panel_of_another_shape_is_not_known(self):
        for tabs in ("changed", {"id": FLOAT_TERM}, 7):
            with self.subTest(tabs=tabs):
                make_record(self.folder, "chat-b", parts={key("unifiedTabs", orca_tab.FLOATING): tabs})
                self.assertIsNone(orca_tab.on_screen(CHAT_A, self.folder))
                self.assertIsNone(orca_tab.on_screen(orca_tab.asker("", TERM), self.folder))
        with self.subTest("no floating panel"):
            make_record(self.folder, "chat-b", parts={key("unifiedTabs", orca_tab.FLOATING): None})
            self.assertIs(orca_tab.on_screen(CHAT_A, self.folder), False)
        with self.subTest("tabs of another shape in it"):
            make_record(self.folder, "chat-b", parts={key("unifiedTabs", orca_tab.FLOATING): [
                7, None, ["x"], {"id": ["x"], "entityId": {"a": 1}}, *FLOATING_TABS]})
            self.assertIs(orca_tab.on_screen(CHAT_A, self.folder), False)
            self.assertIsNone(orca_tab.on_screen(orca_tab.asker(FLOAT_CHAT), self.folder))
        with self.subTest("not JSON"):
            db = make_record(self.folder, "chat-b")
            with sqlite3.connect(db) as connection:
                connection.execute("UPDATE profile_state_document_parts SET payload = '{' WHERE part_key = ?",
                                   (key("unifiedTabs", orca_tab.FLOATING),))
            connection.close()
            self.assertIsNone(orca_tab.on_screen(CHAT_A, self.folder))
            self.assertEqual(orca_tab.active_place(orca_tab.session(db)), ("chat", "chat-b"))  # The rest is still read.


class TerminalTabTests(unittest.TestCase):
    """The tab id of the terminal the worker names by its handle: one `orca terminal show`, faked here."""

    def setUp(self):
        self.calls = []
        self.base = Path(tempfile.mkdtemp(prefix="terminal_tab_"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        for target, name, value in ((ask_popup, "mode", "ask"), (ask_popup, "LOG", str(self.base / "log.txt"))):
            p = patch.object(target, name, value, create=True)
            p.start()
            self.addCleanup(p.stop)
        env = patch.dict(os.environ, {"ORCA_CLI_COMMAND": "fake-orca", "ORCA_TAB_ID": TERM2})
        env.start()
        self.addCleanup(env.stop)

    def tab_for(self, result=None, code=0, stdout=None, error=None):
        def run(args, **kwargs):
            self.calls.append((args, kwargs))
            if error:
                raise error
            out = json.dumps(result).encode() if stdout is None else stdout
            return ask_popup.subprocess.CompletedProcess(args, code, out, b"")
        with patch.object(ask_popup.subprocess, "run", run):
            return ask_popup.terminal_tab("term_1")

    def test_the_tab_id_from_orca(self):
        # As Orca 1.4.321 prints it: everything about the terminal is under result.terminal.
        self.assertEqual(self.tab_for({"ok": True, "result": {"terminal": {
            "handle": "term_1", "tabId": TERM, "leafId": "leaf-1", "title": "shell"}}}), TERM)
        (args, kwargs), = self.calls
        self.assertEqual(args, ["fake-orca", "terminal", "show", "--terminal", "term_1", "--json"])  # open_chat's CLI.
        self.assertEqual(kwargs["timeout"], 5)

    def test_opencodes_own_tab_needs_no_call(self):
        with patch.object(ask_popup, "data", {"tab": TERM, "terminal": "term_1"}, create=True), \
                patch.object(ask_popup, "terminal_tab", side_effect=AssertionError("asked Orca")):
            self.assertEqual(ask_popup.asker(""), orca_tab.asker("", TERM))

    def test_anything_else_is_not_known(self):
        for name, given in (("refused", {"result": {"ok": False, "error": {"message": "no"}}}),
                            ("failed", {"result": {"ok": True, "result": {"terminal": {"tabId": TERM}}}, "code": 1}),
                            ("refused with a terminal", {"result": {"ok": False, "result": {"terminal": {"tabId": TERM}}}}),
                            ("no tabId", {"result": {"ok": True, "result": {"terminal": {"handle": "term_1"}}}}),
                            ("tabId not text", {"result": {"ok": True, "result": {"terminal": {"tabId": 7}}}}),
                            ("tabId not under terminal", {"result": {"ok": True, "result": {"tabId": TERM}}}),
                            ("no terminal", {"result": {"ok": True, "result": {}}}),
                            ("terminal not an object", {"result": {"ok": True, "result": {"terminal": "term_1"}}}),
                            ("terminal is a list", {"result": {"ok": True, "result": {"terminal": [{"tabId": TERM}]}}}),
                            ("terminal is null", {"result": {"ok": True, "result": {"terminal": None}}}),
                            ("result is null", {"result": {"ok": True, "result": None}}),
                            ("no result", {"result": {"ok": True}}),
                            ("result not an object", {"result": {"ok": True, "result": ["x"]}}),
                            ("not an object", {"result": [TERM]}),
                            ("not JSON", {"stdout": b"\xff not json"}),
                            ("timed out", {"error": ask_popup.subprocess.TimeoutExpired("fake-orca", 5)}),
                            ("no CLI", {"error": FileNotFoundError("fake-orca")})):
            with self.subTest(name):
                self.assertEqual(self.tab_for(**given), "")  # Never the popup's own ORCA_TAB_ID.


class PlaceTests(unittest.TestCase):
    """Orca in front, the switch on: a question from a group room's member or from an agent in a terminal pops up when
    what shows it (its room or thread tab, its own chat, its terminal tab) is surely not on screen, as a chat's does,
    and stays when it is on screen or that can't be known. Each test asks each kind: a Claude Code question, a reply
    that ends in a question, another agent's and OpenCode's."""
    setUp, hook, front_now = PopupTests.setUp, PopupTests.hook, PopupTests.front_now
    KINDS = OtherChatTests.KINDS

    def screen(self, *active, rooms=True, in_use="group-1", workspace=BOT, layout=None):
        """A record whose groups show these tabs (one group each, all on screen unless a layout is given), and
        orchestration.db."""
        make_record(self.orca, "chat-b", workspace=workspace, parts={
            **({key("tabGroupLayouts", workspace): layout} if layout is not None else {}),
            key("activeGroupIdByWorktree", workspace): in_use,
            key("tabGroups", workspace): [{"id": f"group-{n}", "activeTabId": tab_id} for n, tab_id in enumerate(active, 1)],
            key("unifiedTabs", workspace): [tab("chat-a"), tab("chat-b"), tab(MEMBER), tab(THREAD_MEMBER),
                                            *OtherChatTests.NOT_CHATS, *PLACE_TABS,
                                            {"id": "settings-1", "entityId": "x", "contentType": "settings"}]})
        if rooms:
            make_rooms(self.orca)

    def appears(self, mode, data, env):
        started = []

        class Window(FakeWindow):
            life = 0.2

            def __init__(window, *args, **kwargs):
                started.append(1)
                FakeWindow.__init__(window, *args, **kwargs)
        with patch.dict(os.environ, env):
            if "ORCA_TAB_ID" not in env:
                os.environ.pop("ORCA_TAB_ID", None)
            self.assertEqual(self.hook(mode, data, Window)[0], 0)
        return bool(started)

    def shown(self, chat):
        """A question from this chat, of each kind."""
        return [self.appears(mode, {**data, "chat": chat} if mode == "ask" else data, {"ORCA_AGENT_SESSION_ID": chat})
                for mode, data in self.KINDS]

    def terminal(self, tab_id, handle=None, own_env=None):
        """A question from an agent in the terminal with this tab id, of each kind: Claude Code's hooks by their
        ORCA_TAB_ID, the worker's by the terminal's handle (the tabId `orca terminal show` gives for it is handle, or
        tab_id), OpenCode by the tab it passes. own_env: the popup's own ORCA_TAB_ID in "ask", which is never the terminal's."""
        self.handles = {"term_1": tab_id if handle is None else handle}
        result = []
        for mode, data in self.KINDS:
            if mode == "ask":
                data = {**data, "chat": "", **({"tab": tab_id} if data["agent"] == "OpenCode" else {"terminal": "term_1"})}
                env = {"ORCA_AGENT_SESSION_ID": ""} | ({"ORCA_TAB_ID": own_env} if own_env else {})
            else:
                env = {"ORCA_AGENT_SESSION_ID": ""} | ({"ORCA_TAB_ID": tab_id} if tab_id else {})
            result.append(self.appears(mode, data, env))
        return result

    def test_a_room_member_with_its_room_on_screen_stays(self):
        for active, in_use in ((("room-tab",), "group-1"), (("terminal-1", "room-tab"), "group-1"),
                               (("room-tab", "editor-1"), "group-2"), (("room-tab", "settings-1"), "group-1")):
            with self.subTest(active=active, in_use=in_use):
                self.screen(*active, in_use=in_use)
                self.assertEqual(self.shown(MEMBER), [False] * 4)

    def test_a_room_member_with_its_room_not_on_screen_pops_up(self):
        for active in (("terminal-1",), ("editor-1",), ("browser-1",), (TERM,), ("other-room-tab",), ("thread-tab",),
                       (orca_tab.TAB + "chat-b",), ("thread-tab", "other-room-tab")):
            with self.subTest(active=active):
                self.screen(*active)
                self.assertEqual(self.shown(MEMBER), [True] * 4)

    def test_a_thread_member_with_its_thread_on_screen_stays(self):
        for active in (("thread-tab",), ("room-tab", "thread-tab")):
            with self.subTest(active=active):
                self.screen(*active)
                self.assertEqual(self.shown(THREAD_MEMBER), [False] * 4)

    def test_a_thread_member_with_its_thread_not_on_screen_pops_up(self):
        for active in (("room-tab",), ("other-thread-tab",), ("terminal-1",), (orca_tab.TAB + "chat-b",),
                       ("room-tab", "other-thread-tab")):
            with self.subTest(active=active):
                self.screen(*active)
                self.assertEqual(self.shown(THREAD_MEMBER), [True] * 4)

    def test_a_room_member_whose_own_chat_is_on_screen_stays(self):
        for member in (MEMBER, THREAD_MEMBER):
            for rooms in (True, False):
                for active in ((orca_tab.TAB + member,), ("terminal-1", orca_tab.TAB + member)):
                    with self.subTest(member=member, rooms=rooms, active=active):
                        self.screen(*active, rooms=rooms)
                        self.assertEqual(self.shown(member), [False] * 4)

    def test_a_room_member_with_no_room_record_stays(self):
        db = Path(self.orca, "orchestration.db")

        def no_table():
            connection = sqlite3.connect(db)
            connection.execute("CREATE TABLE other (id TEXT)")
            connection.commit()
            connection.close()
        for name, make in (("no file", lambda: None), ("no table", no_table),
                           ("another shape", lambda: make_rooms(self.orca, [{**ROOMS[0], "members": "x"}])),
                           ("not in it", lambda: make_rooms(self.orca, [ROOMS[1]])),
                           ("in two", lambda: make_rooms(self.orca, [ROOMS[0], {**ROOMS[1], "members": [
                               {"sessionId": MEMBER}]}]))):
            with self.subTest(name):
                self.screen("terminal-1", rooms=False)
                db.unlink(missing_ok=True)
                make()
                self.assertEqual(self.shown(MEMBER), [False] * 4)
        with self.subTest("locked"):
            self.screen("terminal-1")
            orca = sqlite3.connect(db, timeout=0, isolation_level=None)
            try:
                orca.execute("BEGIN EXCLUSIVE")
                self.assertEqual(self.shown(MEMBER), [False] * 4)
                orca.execute("ROLLBACK")
            finally:
                orca.close()

    def test_a_terminal_on_screen_stays(self):
        for active, in_use in (((TERM,), "group-1"), ((orca_tab.TAB + "chat-b", TERM), "group-1"),
                               ((TERM, "settings-1"), "group-1")):
            with self.subTest(active=active):
                self.screen(*active, in_use=in_use)
                self.assertEqual(self.terminal(TERM), [False] * 4)

    def test_a_terminal_not_on_screen_pops_up(self):
        for active in ((TERM2,), ("terminal-1",), (orca_tab.TAB + "chat-b",), ("room-tab",), ("editor-1", TERM2)):
            with self.subTest(active=active):
                self.screen(*active)
                self.assertEqual(self.terminal(TERM), [True] * 4)
        with self.subTest("another workspace"):
            self.screen(orca_tab.TAB + "chat-b", workspace=REPO)
            self.assertEqual(self.terminal(TERM), [True] * 4)

    def test_a_terminal_not_known_stays(self):
        self.screen(TERM2)
        self.assertEqual(self.terminal("", handle=""), [False] * 4)  # No ORCA_TAB_ID, `orca terminal show` failed.
        self.handles = {}
        for mode, data in self.KINDS:
            if mode == "ask":
                with self.subTest(agent=data["agent"]):  # An OpenCode server for several terminals passes no tab.
                    self.assertFalse(self.appears(mode, {**data, "chat": "", "tab": ""}, {"ORCA_AGENT_SESSION_ID": ""}))

    def test_ask_never_takes_the_popups_own_terminal_tab(self):
        self.screen(TERM)
        self.assertEqual(self.terminal(TERM, own_env=TERM2), [False] * 4)
        self.screen(TERM2)
        self.assertEqual(self.terminal("", handle="", own_env=TERM)[2:], [False] * 2)
        for mode, data in self.KINDS[2:]:
            with self.subTest(agent=data["agent"]):
                self.assertFalse(self.appears(mode, {**data, "chat": ""}, {"ORCA_AGENT_SESSION_ID": "", "ORCA_TAB_ID": TERM}))

    def test_orca_terminal_show_runs_once_for_each_popup(self):
        self.screen(TERM2)
        self.shown_terminals.clear()
        self.assertEqual(self.terminal(TERM), [True] * 4)
        self.assertEqual(self.shown_terminals, ["term_1"])  # Only the worker's question gives a handle.
        self.screen("terminal-1")
        self.shown_terminals.clear()
        self.assertEqual(self.terminal("tab-x", handle=TERM)[2], True)  # The handle's tab, not the OpenCode one.
        self.assertEqual(self.shown_terminals, ["term_1"])
        self.screen(TERM)
        self.assertEqual(self.appears("ask", {**PopupTests.OTHER, "chat": "chat-b", "terminal": "term_1"},
                                      {"ORCA_AGENT_SESSION_ID": ""}), True)  # A chat id comes first: chat-b isn't shown.
        self.assertEqual(self.shown_terminals, ["term_1"])

    def test_going_to_another_app_while_the_terminal_is_found_goes_by_its_list(self):
        self.screen(TERM)
        question = {**PopupTests.OTHER, "chat": "", "terminal": "term_1"}
        orca = self.front
        for listed, now, appears in (((), self.elsewhere, True), ((self.elsewhere,), self.elsewhere, False), ((), "", False)):
            def leave(handle):
                self.front = now
                return TERM
            with self.subTest(listed=listed, now=now), patch.object(ask_popup, "terminal_tab", leave):
                self.front, self.config["SKIP_FRONT"] = orca, list(listed)
                self.assertEqual(self.appears("ask", question, {"ORCA_AGENT_SESSION_ID": ""}), appears)

    def test_the_floating_panel_stays(self):
        self.screen(orca_tab.TAB + "chat-b", "terminal-1")
        self.assertEqual(self.shown(FLOAT_CHAT), [False] * 4)
        self.assertEqual(self.terminal(FLOAT_TERM), [False] * 4)
        self.assertEqual(self.shown("chat-a"), [True] * 4)  # Not in the panel.

    def test_a_record_not_known_stays(self):
        for active in (("settings-1",), ("terminal-1", "settings-1"), ("terminal-9",)):
            with self.subTest(active=active):
                self.screen(*active)
                self.assertEqual(self.shown(MEMBER), [False] * 4)
                self.assertEqual(self.terminal(TERM), [False] * 4)
        with self.subTest("a record that can't be read"):
            Path(self.orca, "profiles", "default", "profile-state.db").write_bytes(b"not a database")
            self.assertEqual(self.shown(MEMBER), [False] * 4)
            self.assertEqual(self.terminal(TERM), [False] * 4)
        with self.subTest("a layout not known"):
            Path(self.orca, "profiles", "default", "profile-state.db").unlink()
            self.screen("terminal-1", "editor-1", layout=["group-1"])
            self.assertEqual(self.shown(MEMBER), [False] * 4)
            self.assertEqual(self.terminal(TERM), [False] * 4)

    def test_the_switch_off_keeps_rooms_and_terminals_in_orca(self):
        self.config["ORCA_OTHER_CHATS"] = False
        self.screen("editor-1")
        with patch.object(orca_tab, "room_of", side_effect=AssertionError("read")):
            self.assertEqual(self.shown(MEMBER), [False] * 4)
            self.assertEqual(self.terminal(TERM), [False] * 4)
        self.assertEqual(self.shown_terminals, [])  # Nothing is asked for a popup that stays.

    def test_another_app_in_front_is_as_before(self):
        self.front = self.elsewhere
        self.screen("room-tab", TERM)
        self.assertEqual(self.shown(MEMBER), [True] * 4)  # Not on the list.
        self.assertEqual(self.terminal(TERM), [True] * 4)
        self.config["SKIP_FRONT"] = [self.front]
        self.assertEqual(self.shown(MEMBER), [False] * 4)
        self.assertEqual(self.terminal(TERM), [False] * 4)

    def test_reads_for_the_choice(self):
        """Deciding reads orchestration.db once for a room member, the profile's record once and the front window
        once, as for a chat."""
        self.screen("terminal-1")
        reads = {"room": 0, "record": 0, "front": 0}
        real_room, real_session, real_front = orca_tab.room_of, orca_tab.session, self.front_now

        def count(name, real):
            def counted(*args, **kwargs):
                reads[name] += 1
                return real(*args, **kwargs)
            return counted
        costs = []
        with patch.object(orca_tab, "room_of", count("room", real_room)), \
                patch.object(orca_tab, "session", count("record", real_session)), \
                patch.object(ask_popup, "front_exe", count("front", real_front)), \
                patch.object(ask_popup, "run_ui", lambda spec, session=None, live_id=None: costs.append(spec["places"])):
            for chat in ("chat-a", MEMBER):
                for mode, data in self.KINDS:
                    with self.subTest(chat=chat, mode=mode):
                        reads.update(room=0, record=0, front=0)
                        self.appears(mode, {**data, "chat": chat} if mode == "ask" else data, {"ORCA_AGENT_SESSION_ID": chat})
                        self.assertEqual(reads, {"room": int(chat == MEMBER), "record": 1, "front": 1})
        self.assertEqual(costs[0], [["chat", "chat-a"]])
        self.assertEqual(costs[-1], [["chat", MEMBER], ["room", ROOM]])


class PlacePopupTests(unittest.TestCase):
    """The whole popup from a room member or a terminal: it closes when the user comes back to its room, thread or
    terminal, unless an answer was started in it; orchestration.db is read once for it."""
    setUp, hook, front_now = PopupTests.setUp, PopupTests.hook, PopupTests.front_now
    closed_here, assert_closed_without_answer, assert_stays = (
        PopupTests.closed_here, PopupTests.assert_closed_without_answer, PopupTests.assert_stays)

    def test_a_room_question_closes_on_its_room_or_thread(self):
        make_rooms(self.orca)
        reads = []
        real = orca_tab.room_of
        for member, target in ((MEMBER, "room-tab"), (THREAD_MEMBER, "thread-tab")):
            with self.subTest(member=member), patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": member}), \
                    patch.object(orca_tab, "room_of", lambda *args: reads.append(args) or real(*args)):
                screen_record(self.orca, target)
                reads.clear()
                self.assert_closed_without_answer(self.hook("pre", PopupTests.PRE, come_back=True))
                self.assertEqual(len(reads), 1)
                self.log.unlink()

    def test_a_terminal_question_closes_on_its_terminal(self):
        screen_record(self.orca, TERM)
        with patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": "", "ORCA_TAB_ID": TERM}):
            self.assert_closed_without_answer(self.hook("pre", PopupTests.PRE, come_back=True))
        self.log.unlink()
        self.handles = {"term_1": TERM}
        with patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": ""}):
            self.assert_closed_without_answer(self.hook("ask", {**PopupTests.OTHER, "chat": "", "terminal": "term_1"},
                                                        come_back=True))
        self.assertEqual(self.shown_terminals, ["term_1"])  # Once, not while watching.

    def test_another_app_in_front_opens_the_window_before_the_terminal_is_found(self):
        """`orca terminal show` can take 5 seconds: the window doesn't wait for it, and coming back to the terminal
        while it still runs counts."""
        screen_record(self.orca, TERM)
        shown, asked = [], []

        class Window(FakeWindow):
            def __init__(window, *args, **kwargs):
                shown.append(time.monotonic())
                FakeWindow.__init__(window, *args, **kwargs)

        def slow(handle):
            asked.append(time.monotonic())
            time.sleep(1)
            return TERM
        start = time.monotonic()
        with patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": ""}), patch.object(ask_popup, "terminal_tab", slow):
            self.assert_closed_without_answer(self.hook("ask", {**PopupTests.OTHER, "chat": "", "terminal": "term_1"},
                                                        Window, come_back=True))
        self.assertLess(shown[0] - start, 0.8)
        self.assertEqual(len(asked), 1)

    def test_another_thread_does_not_close(self):
        make_rooms(self.orca)
        screen_record(self.orca, "other-thread-tab")
        with patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": THREAD_MEMBER}):
            self.assert_stays("pre", PopupTests.PRE, come_back=True)

    def test_started_answer_does_not_close(self):
        make_rooms(self.orca)
        screen_record(self.orca, "room-tab")
        for marker in ("typing", "hold"):
            with self.subTest(marker=marker), patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": MEMBER}):
                sid = "s-" + uuid4().hex
                original = ShortWindow.__init__

                def start(window, *args, **kwargs):
                    original(window, *args, **kwargs)
                    live.path(sid, marker).write_text("1", encoding="utf-8")
                with patch.object(ShortWindow, "__init__", start):
                    self.assert_stays("pre", {**PopupTests.PRE, "session_id": sid}, come_back=True)


if __name__ == "__main__":
    unittest.main()
