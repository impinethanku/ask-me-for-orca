"""Is the chat that asked the one open in Orca right now? Read from Orca's own record of its tabs.

Orca writes what each profile shows into <Orca data folder>/profiles/<profile>/profile-state.db (SQLite), table
profile_state_document_parts, rows with domain 'workspaceSession' whose part_key is a JSON array:
  ["activeWorktreeId"], ["activeWorkspaceKey"]   the workspace shown now, such as "folder:<uuid>" (a bot's home)
  ["activeGroupIdByWorktree", <workspace>]       the tab group in use there
  ["tabGroups", <workspace>]                     the groups, each with id and activeTabId
  ["unifiedTabs", <workspace>]                   the tabs, each with id, entityId (the chat) and contentType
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
CHECK_SEC = 0.25  # How often the record is read while a popup is open: about 1 ms each (open, two queries, close).
DWELL_SEC = 0.5  # How long the chat has to stay open, with Orca in front, before the popup closes.
BEHIND_SEC = 1.0  # The chat is open but Orca is behind another app: ask for the front window less often.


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


def written(db):
    """When Orca last wrote this profile's record. In WAL mode a write goes to the -wal file first."""
    times = []
    for path in (db, db.with_name(db.name + "-wal")):
        try:
            times.append(path.stat().st_mtime)
        except (OSError, ValueError):  # ValueError: a folder name with a NUL in it.
            pass
    return max(times) if times else None


def state_db(folder=None):
    """The record of the profile in use. With several profiles, the one Orca wrote last: Orca writes the open tab
    there within a moment of every switch, and a profile nobody is looking at is not written."""
    try:
        found = [(written(db), db) for db in Path(folder or data_folder(), "profiles").glob("*/profile-state.db")]
    except (OSError, ValueError):
        return None
    found = [(when, db) for when, db in found if when is not None]
    return max(found)[1] if found else None


def parsed(value):
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    return json.loads(value)


def open_chat(db):
    """The chat id of the tab open now in Orca, or "" when it is not a chat or can't be known."""
    try:
        import sqlite3
    except ImportError:
        return ""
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
                return ""  # Another shape than text (an object or a list) is not known; one not written takes the other.
            shown = set(shown) - {None}
            if len(shown) != 1:
                return ""  # None written, or the two disagree.
            workspace = shown.pop()
            if not isinstance(workspace, str) or not workspace:
                return ""
            group_id = part("activeGroupIdByWorktree", workspace)
            groups, tabs = part("tabGroups", workspace), part("unifiedTabs", workspace)
        finally:
            connection.execute("ROLLBACK")
    except (OSError, ValueError, UnicodeDecodeError, TypeError, RecursionError, sqlite3.Error):
        return ""
    finally:
        if connection is not None:
            connection.close()
    if not isinstance(group_id, str) or not isinstance(groups, list) or not isinstance(tabs, list):
        return ""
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


def usable(chat):
    """The chat id a popup can be matched by, or "" (no chat, such as an agent in a terminal, or a bot's group room)."""
    chat = chat.removeprefix("orca_session_id:") if isinstance(chat, str) else ""
    return "" if not chat or chat.startswith(GROUP_CHAT) else chat


def showing(chat, folder=None):
    """The chat is the tab open now in the profile Orca uses. False when that can't be known."""
    chat = usable(chat)
    if not chat:
        return False
    db = state_db(folder)
    return bool(db) and open_chat(db) == chat


class Watch:
    """Says when the user has come back to the chat that asked: it is the open tab and Orca is the front window,
    for DWELL_SEC, so passing through it on the way to another chat doesn't count. Orca's front window is asked
    only while the chat is open (on macOS and Linux each ask starts processes), and less often while Orca is behind."""

    def __init__(self, chat, in_front, folder=None):
        self.chat, self.in_front, self.folder = usable(chat), in_front, folder
        self.due = 0.0
        self.since = None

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
        if not showing(self.chat, self.folder):
            self.since = None
            return False
        if not self.in_front():
            self.since = None
            self.due = now + BEHIND_SEC
            return False
        if self.since is None:
            self.since = now
        return now - self.since >= DWELL_SEC
