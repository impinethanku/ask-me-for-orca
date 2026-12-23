"""Is the chat that asked the one open in Orca right now? Read from Orca's own record of its tabs.

Orca writes what each profile shows into <Orca data folder>/profiles/<profile>/profile-state.db (SQLite), table
profile_state_document_parts, rows with domain 'workspaceSession' whose part_key is a JSON array:
  ["activeWorktreeId"], ["activeWorkspaceKey"]   the workspace shown now, such as "folder:<uuid>" (a bot's home)
  ["activeGroupIdByWorktree", <workspace>]       the tab group in use there
  ["tabGroups", <workspace>]                     the groups, each with id and activeTabId
  ["unifiedTabs", <workspace>]                   the tabs, each with id, entityId (the chat) and contentType
  ["tabGroupLayouts", <workspace>]               how the groups are laid out: {type: "split", first, second} nodes
                                                 down to nodes with a groupId, one for each group shown
A chat's tab is "structured-agent-session-<chat id>". The older table profile_state_documents keeps a stale copy and
is never read. This is Orca's inner format and may change: anything missing or unreadable means "not known", and the
popup stays as it was. The file is opened read-only for one short read at a time, so Orca's writes are not held up.
"""

import json
import os
from pathlib import Path
import sys
import time

import lifecycle

TAB = "structured-agent-session-"
GROUP_CHAT = "bot-group-member-"  # A bot's group room: its open tab has another id, so it is never matched.
CHECK_SEC = 0.25  # How often the cheap checks run: the records' times and sizes, and on Windows the front window.
READ_GAP_SEC = 0.5  # Least time between reads while Orca keeps writing: a read of a real record takes about 10 ms.
DWELL_SEC = 0.5  # How long the chat has to stay open, with Orca in front, before the popup closes.
BEHIND_SEC = 1.0  # Orca is behind another app: ask for the front window less often.
BEHIND_MAX_SEC = 10.0  # On macOS and Linux that gap grows to a tenth of the time behind, up to this.
FRONT_FIRST = os.name == "nt"  # The front window is one cheap call on Windows; on macOS and Linux it starts processes.


def data_folder():
    """The same folder as orcaDataFolder() in worker/asks.mjs. A hook that Claude Code runs may lack
    ORCA_USER_DATA_PATH, so the worker's own value (lifecycle.ALIVE) comes next."""
    given = os.environ.get("ORCA_USER_DATA_PATH") or lifecycle.read_alive().get("profile")
    if given:
        return Path(str(given))
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "orca"
    if sys.platform == "linux":
        return Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "orca"
    return Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / "orca"


def stamp(folder=None):
    """Each profile's record and its -wal (in WAL mode a write goes there first) as (path, time, size): a change
    here is the only sign that the open tab may have changed. None when the folder can't be listed."""
    found = []
    try:
        for db in Path(folder or data_folder(), "profiles").glob("*/profile-state.db"):
            for path in (db, db.with_name(db.name + "-wal")):
                try:
                    info = path.stat()
                except (OSError, ValueError):  # ValueError: a folder name with a NUL in it.
                    continue
                found.append((str(path), info.st_mtime_ns, info.st_size))
    except (OSError, ValueError):
        return None
    return sorted(found)


def state_db(folder=None):
    """The record of the profile in use. With several profiles, the one Orca wrote last: Orca writes the open tab
    there within a moment of every switch, and a profile nobody is looking at is not written."""
    written = {}
    for path, when, _ in stamp(folder) or ():
        db = path[:-len("-wal")] if path.endswith("-wal") else path
        written[db] = max(written.get(db, when), when)
    return Path(max((when, db) for db, when in written.items())[1]) if written else None


def parsed(value):
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    return json.loads(value)


UNREADABLE = object()


def session(db):
    """(the group in use, the groups, the tabs, the layout) of the workspace shown now, or None when that can't be read.
    The layout is None when Orca wrote none."""
    try:
        import sqlite3
    except ImportError:
        return None
    connection = None
    try:
        connection = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25,
                                     isolation_level=None)
        connection.execute("BEGIN")  # One snapshot for both queries; a read never blocks Orca's writes for long.
        try:
            keys = {}
            for (key,) in connection.execute("SELECT part_key FROM profile_state_document_parts "
                                             "WHERE domain = 'workspaceSession'"):
                try:
                    name = parsed(key)
                except (ValueError, UnicodeDecodeError, TypeError, RecursionError):
                    continue
                if isinstance(name, list) and name and all(isinstance(part, str) for part in name):
                    keys[tuple(name)] = key

            def part(*name):
                key = keys.get(name)
                if key is None:
                    return None
                row = connection.execute("SELECT payload FROM profile_state_document_parts "
                                         "WHERE domain = 'workspaceSession' AND part_key = ?", (key,)).fetchone()
                return parsed(row[0]) if row and row[0] is not None else None

            shown = [part("activeWorktreeId"), part("activeWorkspaceKey")]
            if any(value is not None and not isinstance(value, str) for value in shown):
                return None  # Another shape than text (an object or a list) is not known; one not written takes the other.
            shown = set(shown) - {None}
            if len(shown) != 1:
                return None  # None written, or the two disagree.
            workspace = shown.pop()
            if not workspace:
                return None
            group_id = part("activeGroupIdByWorktree", workspace)
            groups, tabs = part("tabGroups", workspace), part("unifiedTabs", workspace)
            try:
                layout = part("tabGroupLayouts", workspace)
            except (ValueError, UnicodeDecodeError, TypeError, RecursionError):
                layout = UNREADABLE  # Only the groups on screen are then not known: the open tab still is.
        finally:
            connection.execute("ROLLBACK")
    except (OSError, ValueError, UnicodeDecodeError, TypeError, RecursionError, sqlite3.Error):
        return None
    finally:
        if connection is not None:
            connection.close()
    if not isinstance(group_id, str) or not isinstance(groups, list) or not isinstance(tabs, list):
        return None
    return group_id, groups, tabs, layout


def open_chat(db):
    """The chat id of the tab open now in the group in use (where the user types), or "" when it is not a chat or
    can't be known. Other groups of a split screen are not looked at: on_screen looks at every group."""
    return active_chat(session(db))


def active_chat(found):
    """open_chat from what session() read."""
    if found is None:
        return ""
    group_id, groups, tabs, _ = found
    group = [g for g in groups if isinstance(g, dict) and g.get("id") == group_id]
    tab_id = group[0].get("activeTabId") if len(group) == 1 else None
    if not isinstance(tab_id, str) or not tab_id.startswith(TAB):
        return ""
    chat = tab_id[len(TAB):]
    # The tab list has to say the same: that tab is a chat, and this chat.
    tab = [t for t in tabs if isinstance(t, dict) and t.get("id") == tab_id]
    if len(tab) != 1 or tab[0].get("entityId") != chat or tab[0].get("contentType") != "agent-session":
        return ""
    return chat


NOT_CHATS = ("room", "terminal", "browser", "editor")  # The tab kinds seen in Orca's record that are surely not a chat.


def shown_groups(group_ids, layout):
    """The ids of the groups on screen, from the layout, or None when that can't be known. Each group has to be in it
    once and nothing else; a node with a groupId is a group (the name of its type is not known). With no layout, a
    workspace of one group shows that one."""
    if layout is None:
        return set(group_ids) if len(group_ids) == 1 else None
    found = []

    def walk(node, depth=0):
        if not isinstance(node, dict) or depth > 32:
            return False
        if "groupId" in node:
            found.append(node["groupId"])
            return isinstance(node["groupId"], str)
        return node.get("type") == "split" and walk(node.get("first"), depth + 1) and walk(node.get("second"), depth + 1)
    if not walk(layout) or len(found) != len(set(found)) or set(found) != set(group_ids):
        return None
    return set(found)


def shown_chats(db):
    """The chats on screen now in Orca, in every group of the workspace shown (a split screen has more than one), as a
    set: empty when every tab on screen is surely not a chat (a terminal, a file). None when that can't be known: the
    record can't be read or has another shape, a group on screen has no tab, or a tab is of a kind not known."""
    return screen_chats(session(db))


def screen_chats(found):
    """shown_chats from what session() read."""
    if found is None:
        return None
    group_id, groups, tabs, layout = found
    if not all(isinstance(g, dict) and isinstance(g.get("id"), str) for g in groups):
        return None
    ids = [g["id"] for g in groups]
    if len(ids) != len(set(ids)) or group_id not in ids:
        return None
    on_screen = shown_groups(ids, layout)
    if on_screen is None:
        return None
    chats = set()
    for group in groups:
        if group["id"] not in on_screen:
            continue
        tab_id = group.get("activeTabId")
        tab = [t for t in tabs if isinstance(t, dict) and t.get("id") == tab_id] if isinstance(tab_id, str) else []
        if len(tab) != 1:
            return None
        kind, chat = tab[0].get("contentType"), tab[0].get("entityId")
        if kind == "agent-session":
            if not isinstance(chat, str) or not chat or tab_id != TAB + chat:
                return None
            chats.add(chat)
        elif kind not in NOT_CHATS:
            return None
    return chats


def usable(chat):
    """The chat id a popup can be matched by, or "" (no chat, such as an agent in a terminal, or a bot's group room)."""
    chat = chat.removeprefix("orca_session_id:") if isinstance(chat, str) else ""
    return "" if not chat or chat.startswith(GROUP_CHAT) else chat


def shown_chat(folder=None):
    """The chat open now in the group in use, in the profile Orca uses, or "" when that tab is not a chat or that
    can't be known (open_chat). The popup goes by on_screen, which sees every group."""
    db = state_db(folder)
    return open_chat(db) if db else ""


def showing(chat, folder=None):
    """The chat is the tab open now in the group in use, in the profile Orca uses. False when that can't be known."""
    chat = usable(chat)
    return bool(chat) and shown_chat(folder) == chat


def on_screen(chat, folder=None):
    """Whether the chat is on screen now in the profile Orca uses, by the same rule the popup appears by (shown_chats):
    True when any group shows it, False when it is surely in none, None when that can't be known. When the other
    groups can't be known (shown_chats gives None), the group in use showing it is still True; not knowing is never
    False. One read of the record for both."""
    chat = usable(chat)
    db = state_db(folder) if chat else None
    found = session(db) if db else None
    if found is None:
        return None
    chats = screen_chats(found)
    if chats is not None:
        return chat in chats
    return True if active_chat(found) == chat else None


class Watch:
    """Says when the user has come back to the chat that asked: it is on screen in Orca, in any group of a split
    screen (on_screen), and Orca is the front window, for DWELL_SEC, so passing through it on the way to another chat
    doesn't count. Only coming back counts: the user has to have been seen elsewhere first, in another app or with
    the chat surely not on screen in Orca (another chat, a terminal, a file). A chat already on screen when the
    popup appeared doesn't close it, and "not known" (the front window or the record couldn't be read, a tab of a
    kind not known) is not elsewhere. A popup can stay folded for hours,
    so the record is read only when its files change (at most every READ_GAP_SEC) or, on Windows, when Orca comes to
    the front; nothing is read on Windows while Orca is behind. On macOS and Linux the front window is asked while
    the chat was found open, and while it is not until the user has been seen elsewhere: going to another app or back
    changes nothing in the record."""

    def __init__(self, chat, in_front, folder=None):
        self.chat, self.in_front, self.folder = usable(chat), in_front, folder
        self.due = 0.0
        self.since = None
        self.away = None  # Since when the front window has been asked less often (macOS and Linux).
        self.ask_due = 0.0  # macOS and Linux, chat not open: when the front window may be asked next.
        self.front = False  # Orca was in front at the last ask (Windows).
        self.left = False  # The user was seen elsewhere since the popup appeared: another app, or not on the chat.
        self.read, self.read_at, self.open = object(), float("-inf"), False  # Files when last read, when, result.

    def back(self, now=None):
        """Any problem reading the record or asking for the front window means "not known": the popup stays open."""
        try:
            return self.check(now)
        except Exception:
            self.since = None
            return False

    def check(self, now):
        if not self.chat:
            return False
        now = time.monotonic() if now is None else now
        if now < self.due:
            return False
        self.due = now + CHECK_SEC
        came = False
        if FRONT_FIRST:
            front = self.in_front()
            came, self.front = front and not self.front, front
            if not front:
                return self.behind(now, front)
        files = stamp(self.folder)
        if came or files != self.read and now - self.read_at >= READ_GAP_SEC:
            seen = on_screen(self.chat, self.folder)
            was_open = self.open
            self.read, self.read_at, self.open = files, now, seen is True
            self.left = self.left or seen is False  # The chat is surely not on screen in Orca.
            if self.open and not was_open:
                self.away = None  # The chat has just been opened: ask for the front window often again.
                self.ask_due = 0.0
        if not self.open:
            self.since = None
            if FRONT_FIRST or self.left:
                self.away = None
                return False
            # macOS and Linux: going to another app changes nothing in the record, so until the user has been seen
            # elsewhere (the screen not known) the front window is asked here too, as rarely as while Orca is behind.
            # Only that ask is spaced out: the record is still looked at every CHECK_SEC, so another chat is seen.
            if now >= self.ask_due:
                self.behind(now, self.in_front())
                self.ask_due, self.due = self.due, now + CHECK_SEC
            return False
        if not FRONT_FIRST:
            front = self.in_front()
            if not front:
                return self.behind(now, front)
        self.away = None
        if files != self.read:
            return False  # Orca wrote since the last read: the chat may be gone, so wait for the next read.
        if self.since is None:
            self.since = now
        return self.left and now - self.since >= DWELL_SEC

    def behind(self, now, front=False):
        """front is what in_front gave: False when another app is surely in front, None when that can't be told."""
        self.left = self.left or front is False
        self.since = None
        if FRONT_FIRST:
            self.due = now + BEHIND_SEC
            return False
        # Each ask starts two processes, and a folded popup can wait for hours: the longer Orca stays behind, the
        # less often it is asked, at the cost of closing a little later after coming back.
        self.away = now if self.away is None else self.away
        self.due = now + min(BEHIND_MAX_SEC, max(BEHIND_SEC, (now - self.away) / 10))
        return False
