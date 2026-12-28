"""Is the place that asked (a chat, a group room, a terminal) on screen in Orca right now? Read from Orca's own record
of its tabs.

Orca writes what each profile shows into <Orca data folder>/profiles/<profile>/profile-state.db (SQLite), table
profile_state_document_parts, rows with domain 'workspaceSession' whose part_key is a JSON array:
  ["activeWorktreeId"]                           the workspace shown now: "<repository id>::<path>" (a repository's
                                                 worktree) or "folder:<uuid>" (a folder, such as a bot's home)
  ["activeWorkspaceKey"]                         the same one: "worktree:<repository id>::<path>" or "folder:<uuid>"
  ["activeGroupIdByWorktree", <workspace>]       the tab group in use there; <workspace> is as in activeWorktreeId
  ["tabGroups", <workspace>]                     the groups, each with id and activeTabId
  ["unifiedTabs", <workspace>]                   the tabs, each with id, entityId (the chat) and contentType
  ["tabGroupLayouts", <workspace>]               how the groups are laid out: {type: "split", first, second} nodes
                                                 down to nodes with a groupId, one for each group shown
A chat's tab is "structured-agent-session-<chat id>". A group room's tab has contentType "room" and the room's or one
of its threads' id as entityId; it shows only the member chats of that room or that thread. A terminal's tab has
contentType "terminal" and the tab id (ORCA_TAB_ID in the terminal) as id. The floating terminal panel's tabs are under
the workspace "global-floating-terminal", which is shown over any screen: whether it is open is not in the record.
Only one activeWorktreeId is kept for every Orca window: with more than one window (window-list.json beside the record,
{"version": 1, "windows": [{"windowKey": "main", "kind": "main", ...}]}) what the others show is not known.
The workspace's tabs are on screen only in Orca's "terminal" view: active-view.json beside the record says which view is
open ({"activeView": "terminal"}, or "settings", "tasks" and others), and the record itself still names the last tab.
Its "activity" view shows the terminal of the agent picked there, so what is on screen in it is not known.
The older table profile_state_documents keeps a stale copy and is never read.

Which room a member chat ("bot-group-member-<uuid>") is in comes from <Orca data folder>/orchestration.db, table
bot_groups(id, record): record is JSON with id, members[].sessionId and threads[].id, threads[].members[].sessionId.

This is Orca's inner format and may change: anything missing or unreadable means "not known", and the popup stays as
it was. The file is opened read-only for one short read at a time, so Orca's writes are not held up.
"""

import json
import os
from pathlib import Path
import sys
import time

import lifecycle

TAB = "structured-agent-session-"
GROUP_CHAT = "bot-group-member-"  # A member chat of a bot's group room: the room's tab shows it too.
FLOATING = "global-floating-terminal"  # The floating terminal panel's workspace.
NOT_KNOWN = ("not known", "")  # In a set of places: something else, not known what, may show the one that asked.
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


VIEW = "active-view.json"  # Beside each profile's record: the view Orca shows (in_another_view).


def view_stamp(folder=None):
    """As stamp, for each profile's active-view.json: a change of view alone is not written to the record. Apart from
    stamp, whose paths state_db takes for records."""
    found = []
    try:
        for path in Path(folder or data_folder(), "profiles").glob("*/" + VIEW):
            try:
                info = path.stat()
            except (OSError, ValueError):
                continue
            found.append((str(path), info.st_mtime_ns, info.st_size))
    except (OSError, ValueError):
        return None
    return sorted(found)


# The views that surely show none of the workspace's tabs.
OTHER_VIEWS = ("settings", "tasks", "automations", "space", "skills", "plugins", "artifacts", "mobile")


def in_another_view(db):
    """Whether Orca shows a view with none of the workspace's tabs on screen (OTHER_VIEWS), from active-view.json beside
    the record in use. None for "activity", any other name and a file that can't be read or has another shape: what is
    on screen is not known. No file counts as the workspace. Never raises."""
    try:
        view = json.loads(Path(db).with_name(VIEW).read_text(encoding="utf-8"))["activeView"]
    except FileNotFoundError:
        return False
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None
    if view == "terminal":
        return False
    return True if view in OTHER_VIEWS else None


def parsed(value):
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    return json.loads(value)


def workspace_of(key):
    """The workspace an activeWorkspaceKey names, as activeWorktreeId and the other keys write it: a worktree's without
    "worktree:", a folder's as it is. None for any other text."""
    kind, _, name = key.partition(":")
    if not name:
        return None
    return name if kind == "worktree" else key if kind == "folder" else None


UNREADABLE = object()


def session(db):
    """(the group in use, the groups, the tabs, the layout, the floating panel's tabs) of the workspace shown now, or
    None when that can't be read. The layout and the floating panel's tabs are None when Orca wrote none."""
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

            worktree, shown_key = part("activeWorktreeId"), part("activeWorkspaceKey")
            if any(value is not None and not isinstance(value, str) for value in (worktree, shown_key)):
                return None  # Another shape than text (an object or a list) is not known; one not written takes the other.
            workspace = worktree if shown_key is None else workspace_of(shown_key)
            if not workspace or worktree not in (None, workspace):
                return None  # None written, a key of another shape, or the two disagree.
            group_id = part("activeGroupIdByWorktree", workspace)
            groups, tabs = part("tabGroups", workspace), part("unifiedTabs", workspace)
            try:
                layout = part("tabGroupLayouts", workspace)
            except (ValueError, UnicodeDecodeError, TypeError, RecursionError):
                layout = UNREADABLE  # Only the groups on screen are then not known: the open tab still is.
            try:
                floating = part("unifiedTabs", FLOATING)
            except (ValueError, UnicodeDecodeError, TypeError, RecursionError):
                floating = UNREADABLE
        finally:
            connection.execute("ROLLBACK")
    except (OSError, ValueError, UnicodeDecodeError, TypeError, RecursionError, sqlite3.Error):
        return None
    finally:
        if connection is not None:
            connection.close()
    if not isinstance(group_id, str) or not isinstance(groups, list) or not isinstance(tabs, list):
        return None
    return group_id, groups, tabs, layout, floating


def active_place(found):
    """The place the tab open now in the group in use (where the user types) shows, from what session() read:
    ("chat", chat id), ("room", room or thread id) or ("terminal", tab id). None when it is none of these or can't be
    known. Other groups of a split screen are not looked at: on_screen looks at every group."""
    if found is None:
        return None
    group_id, groups, tabs = found[:3]
    group = [g for g in groups if isinstance(g, dict) and g.get("id") == group_id]
    tab_id = group[0].get("activeTabId") if len(group) == 1 else None
    if not isinstance(tab_id, str):
        return None
    tab = [t for t in tabs if isinstance(t, dict) and t.get("id") == tab_id]
    if len(tab) != 1:
        return None
    return place_of(tab_id, tab[0]) or None


def place_of(tab_id, tab):
    """The place a tab shows: ("chat", ...), ("room", ...) or ("terminal", ...); () for a tab that surely shows none
    (a file, a browser); None when that can't be known."""
    kind, entity = tab.get("contentType"), tab.get("entityId")
    if kind == "agent-session":
        # The tab id and the tab list have to say the same chat.
        return ("chat", entity) if isinstance(entity, str) and entity and tab_id == TAB + entity else None
    if kind == "room":
        return ("room", entity) if isinstance(entity, str) and entity else None
    if kind == "terminal":
        return ("terminal", tab_id) if tab_id else None
    return () if kind in NOT_PLACES else None


NOT_PLACES = ("browser", "editor")  # The tab kinds seen in Orca's record that surely show no chat, room or terminal.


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


def screen_chats(found):
    """The places on screen now in Orca, in every group of the workspace shown (a split screen has more than one), from
    what session() read, as a set of ("chat", chat id), ("room", room or thread id) and ("terminal", tab id): empty
    when every tab on screen surely shows none of them (a file, a browser). None when that can't be known: the record
    can't be read or has another shape, a group on screen has no tab, or a tab is of a kind not known."""
    if found is None:
        return None
    group_id, groups, tabs, layout = found[:4]
    if not all(isinstance(g, dict) and isinstance(g.get("id"), str) for g in groups):
        return None
    ids = [g["id"] for g in groups]
    if len(ids) != len(set(ids)) or group_id not in ids:
        return None
    on_screen = shown_groups(ids, layout)
    if on_screen is None:
        return None
    places = set()
    for group in groups:
        if group["id"] not in on_screen:
            continue
        tab_id = group.get("activeTabId")
        tab = [t for t in tabs if isinstance(t, dict) and t.get("id") == tab_id] if isinstance(tab_id, str) else []
        if len(tab) != 1:
            return None
        place = place_of(tab_id, tab[0])
        if place is None:
            return None
        if place:
            places.add(place)
    return places


def usable(chat):
    """The chat id a popup can be matched by, or "" (no chat, such as an agent in a terminal)."""
    return chat.removeprefix("orca_session_id:") if isinstance(chat, str) else ""


def member_of(chat, folder=None):
    """The group room, or the room's thread, whose member chat this is, and the chat's bot, both by id, from
    orchestration.db; None when that can't be known: no file, no table (an older Orca), locked, the chat in no room or
    in more than one. A group whose record can't be read or has another shape is left out: the others still count. One
    short read-only read; never raises."""
    try:
        import sqlite3
        db = Path(folder or data_folder(), "orchestration.db")
        if not db.is_file():
            return None
        connection = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25, isolation_level=None)
        try:
            rows = connection.execute("SELECT record FROM bot_groups").fetchall()
        finally:
            connection.close()
        found = []
        for (record,) in rows:
            try:
                found += places_in_group(chat, parsed(record))
            except Exception:  # Another shape (a list, no members, a member not an object): only this group is left out.
                continue
        return found[0] if len(found) == 1 else None
    except Exception:  # Any problem with the file.
        return None


def claude_session(chat, folder=None):
    """The Claude session the chat runs now, by Orca's record (agent-session-domain.db), or None when that can't be
    known. One short read-only read; never raises."""
    try:
        import sqlite3
        db = Path(folder or data_folder(), "agent-session-domain.db")
        if not db.is_file():
            return None
        connection = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25, isolation_level=None)
        try:
            row = connection.execute("SELECT adopted_native_id FROM agent_session_records WHERE session_id = ?",
                                     (chat,)).fetchone()
        finally:
            connection.close()
        return row[0] if row else None
    except Exception:  # Any problem with the file.
        return None


def room_of(chat, folder=None):
    """The id of the room or thread member_of finds, or None."""
    member = member_of(chat, folder)
    return member[0] if member else None


def places_in_group(chat, group):
    """(room or thread id, bot id) for each time the chat is a member of the group's room or of its threads. Raises on
    a group of another shape."""
    found, threads = [], group.get("threads", [])
    if not isinstance(threads, list):
        raise ValueError("threads of another shape")
    for place in (group, *threads):
        if not isinstance(place["id"], str) or not place["id"] or not isinstance(place["members"], list):
            raise ValueError("a group of another shape")
        found += [(place["id"], member.get("botId")) for member in place["members"] if member.get("sessionId") == chat]
    return found


def asker(chat="", tab="", folder=None):
    """What shows the one that asked, as a set of places as screen_chats gives them: its chat and, for a member of a
    group room, the room's or the thread's tab (orchestration.db, read once); an agent in a terminal with no chat id,
    its terminal tab. NOT_KNOWN in it: the room couldn't be found, so the chat is never surely off screen. Empty when
    nothing in Orca shows it (an agent outside Orca)."""
    chat = usable(chat)
    if chat:
        if not chat.startswith(GROUP_CHAT):
            return frozenset({("chat", chat)})
        room = room_of(chat, folder)
        return frozenset({("chat", chat), ("room", room) if room else NOT_KNOWN})
    return frozenset({("terminal", tab)}) if isinstance(tab, str) and tab else frozenset()


def as_places(places):
    """A set of places from a list of [kind, id] pairs (as a popup's spec keeps them) or a set; anything else is left
    out."""
    try:
        return frozenset(tuple(p) for p in places if isinstance(p, (list, tuple)) and len(p) == 2
                         and all(isinstance(part, str) for part in p))
    except TypeError:
        return frozenset()


def floating(found, places):
    """The chat or the terminal that asked is a tab of the floating panel, or that panel's tabs can't be read: it may
    be open over any screen, and that isn't in the record."""
    tabs = found[4]
    if tabs is None:
        return False
    if not isinstance(tabs, list):
        return any(kind in ("chat", "terminal") for kind, _ in places)
    for tab in tabs:
        ids = [tab.get(name) for name in ("id", "entityId")] if isinstance(tab, dict) else []
        ids = [value for value in ids if isinstance(value, str) and value]
        if any(("terminal", value) in places or ("chat", value) in places or
               value.startswith(TAB) and ("chat", value[len(TAB):]) in places for value in ids):
            return True
    return False


def several_windows(db):
    """Orca has a window besides the main one, from window-list.json beside the record in use. No file counts as one
    window. None when the file can't be read or has another shape or version: not known. Never raises."""
    try:
        listed = json.loads(Path(db).with_name("window-list.json").read_text(encoding="utf-8"))
        if listed["version"] != 1 or not isinstance(listed["windows"], list):
            return None
        return any(isinstance(w, dict) and isinstance(w.get("kind"), str) and w["kind"] != "main"
                   for w in listed["windows"])
    except FileNotFoundError:
        return False
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None


def on_screen(places, folder=None):
    """Whether the one that asked is on screen now in the profile Orca uses, by the same rule the popup appears by:
    places is what shows it (asker). True when any group shows one of them, False when surely none does, None when
    that can't be known. When the other groups can't be known (screen_chats gives None), the group in use showing one
    is still True; not knowing is never False. A chat or a terminal that is a tab of the floating panel is not known.
    In a view that shows none of the workspace's tabs (in_another_view) none of them is on screen, as when every tab on
    screen is a file; in a view not known, nothing is known. With more than one Orca window, not found is not known
    either (several_windows). One read of the record for all of it."""
    places = as_places(places)
    shown = places - {NOT_KNOWN}
    db = state_db(folder) if shown else None
    found = session(db) if db else None
    if found is None or floating(found, shown):
        return None
    another = in_another_view(db)
    if another is None:
        return None
    on = set() if another else screen_chats(found)
    if on is not None:
        if on & shown:
            return True
        return None if NOT_KNOWN in places or several_windows(db) is not False else False
    return True if active_place(found) in shown else None


class Watch:
    """Says when the user has come back to the place that asked (a chat, a room, a terminal; "the chat" below): it is
    on screen in Orca, in any group of a split screen (on_screen), and Orca is the front window, for DWELL_SEC, so
    passing through it on the way to another chat doesn't count. Only coming back counts: the user has to have been
    seen elsewhere first, in another app or with the chat surely not on screen in Orca (another chat, a terminal, a
    file). A chat already on screen when the popup appeared doesn't close it, and "not known" (the front window or the
    record couldn't be read, a tab of a kind not known) is not elsewhere. A popup can stay folded for hours, so the
    record is read only when its files change (at most every READ_GAP_SEC) or, on Windows, when Orca comes to the
    front; nothing is read on Windows while Orca is behind. On macOS and Linux the front window is asked while the
    chat was found open, and while it is not until the user has been seen elsewhere: going to another app or back
    changes nothing in the record."""

    def __init__(self, places, in_front, folder=None):
        """places: what shows the one that asked (asker), read once for the popup: the room of a chat doesn't change."""
        self.places, self.in_front, self.folder = as_places(places), in_front, folder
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
        if not self.places - {NOT_KNOWN}:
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
        files = stamp(self.folder), view_stamp(self.folder)
        if came or files != self.read and now - self.read_at >= READ_GAP_SEC:
            seen = on_screen(self.places, self.folder)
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
