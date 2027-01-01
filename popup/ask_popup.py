"""Claude Code hooks for AskUserQuestion, Stop and UserPromptSubmit."""

import ctypes
import ctypes.util
from contextlib import ExitStack, contextmanager
import json
import ntpath
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid

import ask_config
import lifecycle
import live
import orca_tab
from ask_popup_question import has_word, is_question, tail_lines
from popup_session import PopupSession

HERE = str(ask_config.HERE)
UI = os.path.join(HERE, "ask_popup_ui.ps1")
UI_WV = os.path.join(HERE, "ask_popup_wv.ps1")
LOG = os.path.join(tempfile.gettempdir(), "claude_ask_popup.log")
NO_WINDOW = 0x08000000
LOG_MAX = 256 * 1024  # One older file is kept beside it.
NO_X11_MARK = ".no_xwayland_notice"  # In ask_config.LIVE, so each installed copy has its own. worker/main.mjs removes it.
# Whether the last Linux window could show: "ok" (the GTK page showed), "xwayland" or "display" (it refused).
# The panel warning (worker/main.mjs) reads it; NO_X11_MARK only records that the chat was told.
SCREEN_STATE = ".screen_state"
NO_SCREEN_TEXT = {
    "en": "Ask Me can't show its popup: no screen reached it (neither DISPLAY nor WAYLAND_DISPLAY is set). "
          "Answer in the chat. To stop this message, turn off the Ask Me plugin in Orca.",
    "ko": "Ask Me 팝업을 띄울 화면을 찾지 못했습니다(DISPLAY도 WAYLAND_DISPLAY도 없음). 채팅에서 답하세요. "
          "이 안내를 그만 보려면 Orca에서 Ask Me 플러그인을 끄세요.",
}
NO_X11_TEXT = {
    "en": "Ask Me can't show its popup here. On Linux it needs X11, and this Wayland session has no XWayland. "
          "Install XWayland (the xwayland package) and sign in again, or answer in the chat. "
          "To stop this message, turn off the Ask Me plugin in Orca.",
    "ko": "Ask Me 팝업을 띄울 수 없습니다. Linux에서는 X11이 필요한데 이 Wayland 세션에는 XWayland가 없습니다. "
          "XWayland(xwayland 패키지)를 설치하고 다시 로그인하거나, 채팅에서 답하세요. "
          "이 안내를 그만 보려면 Orca에서 Ask Me 플러그인을 끄세요.",
}
# When popups showed earlier since the plugin started and XWayland then stopped answering: nothing to install.
LOST_X11_TEXT = {
    "en": "Ask Me couldn't show its popup because XWayland isn't responding. It usually comes back on its own, "
          "so the next question may pop up normally. If it keeps failing, restart the computer. "
          "You can also answer in the chat. To stop this message, turn off the Ask Me plugin in Orca.",
    "ko": "XWayland가 응답하지 않아 Ask Me 팝업을 띄우지 못했습니다. 보통 저절로 돌아오니 다음 질문은 팝업으로 뜰 수 있습니다. "
          "계속 팝업이 뜨지 않으면 컴퓨터를 다시 시작하세요. 채팅에서 답해도 됩니다. "
          "이 안내를 그만 보려면 Orca에서 Ask Me 플러그인을 끄세요.",
}
no_x11 = ""  # "xwayland" or "display" when the Linux window refused to open for lack of a screen.
x11_lost = False  # The refusal came after a popup had shown since the plugin started (SCREEN_STATE was "ok").


def no_x11_notice(once=True):
    """The line telling the user why no popup appeared, unless asked for directly: once after each start of the
    Orca plugin, which removes the mark (worker/main.mjs), and once more each time popups showed in between
    (screen_after removes it then)."""
    if not no_x11:
        return ""
    if once:
        # Only the call that creates the mark tells, so questions asked at the same moment don't both tell.
        try:
            ask_config.LIVE.mkdir(parents=True, exist_ok=True)
            os.close(os.open(ask_config.LIVE / NO_X11_MARK, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            return ""
        except OSError:
            pass
    cfg = globals().get("config")
    texts = NO_SCREEN_TEXT if no_x11 == "display" else LOST_X11_TEXT if x11_lost else NO_X11_TEXT
    return texts.get(cfg.get("LANGUAGE") if isinstance(cfg, dict) else "en", texts["en"])


def write_whole(path, text):
    """Write a small state file so a reader never sees it half written (a temporary file, then a rename)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")  # Unique even for two writes in one process.
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def screen_refusal(code, err, env=None):
    """Which screen problem ask_popup_gtk.py refused with (exit 3 and its own words): "xwayland", "display" or ""."""
    if code != 3:
        return ""
    if "needs XWayland" in err:
        return "xwayland"
    if "WAYLAND_DISPLAY are missing" in err:
        return "display"
    if "GTK cannot open the display" in err and (os.environ if env is None else env).get("WAYLAND_DISPLAY"):
        # DISPLAY is still set but nothing answers on it: under Wayland that is XWayland gone (crashed or stopped).
        return "xwayland"
    return ""


def note_screen(state):
    """Record for the panel whether the Linux window could show (SCREEN_STATE)."""
    try:
        write_whole(ask_config.LIVE / SCREEN_STATE, state)
    except OSError as exc:
        log(f"screen state {exc!r}")


def screen_after(refused):
    """After a Linux window ended. A refusal right after a popup showed means XWayland stopped answering, not that it
    was never there. A window that showed (the GTK page wrote "ok") lets the chat be told again if popups stop."""
    global no_x11, x11_lost
    try:
        before = (ask_config.LIVE / SCREEN_STATE).read_text(encoding="utf-8").strip()
    except OSError:
        before = ""
    if refused:
        no_x11 = refused
        x11_lost = before == "ok"
        note_screen(refused)
    elif before == "ok":
        # A window whose page showed, or one that ended another way after it (crash, time limit), removes the mark.
        # A refusal never does, so refusals at the same moment still tell once.
        try:
            (ask_config.LIVE / NO_X11_MARK).unlink(missing_ok=True)
        except OSError as exc:
            log(f"notice mark {exc!r}")


def board_resend():
    """보드에서 '다시 보내기'를 누른 답(세션이 못 읽은 답)이 있으면 그 글. 보낸 것으로 표시한다."""
    if not config['BOARD_SYNC']:
        return None
    try:
        with open(BS, encoding="utf-8") as f:
            r = json.load(f)
        if r.get("state") != "resend":
            return None
        r["state"], r["at"] = "resent", time.time()
        with open(BS, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False)
        return r.get("text")
    except (OSError, ValueError):
        return None


# The question currently on the board. A board answer counts only for this question (see board_answer).
ASKED = {}


def board_put(spec, answerable):
    if not config['BOARD_SYNC']:
        return None
    try:
        os.makedirs(BOARD, exist_ok=True)
        Path(BA).unlink(missing_ok=True)
        ASKED.clear()
        ASKED.update(qid=uuid.uuid4().hex, created=time.time(), mode=spec.get("mode"),
                     keys={q.get("question") or "" for q in spec.get("questions") or []},
                     order=[q.get("question") for q in spec.get("questions") or []] if spec.get("indexed") else None)
        if ASKED["order"] and len(ASKED["keys"]) < len(ASKED["order"]):
            answerable = False  # The board names answers by the question's text, so equal ones are left to the popup.
        body = {"sid": data.get("session_id", ""), "cwd": data.get("cwd", ""), "created": ASKED["created"],
                "qid": ASKED["qid"], "answerable": answerable,
                **{k: spec[k] for k in ("mode", "questions", "text") if k in spec}}
        tmp = BQ + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False)
        os.replace(tmp, BQ)
    except Exception as e:
        log(f"{mode} board_put {e!r}")


def board_clear():
    if not config['BOARD_SYNC']:
        return None
    for f in (BQ, BA):
        try:
            os.remove(f)
        except OSError:
            pass


def filled(value):
    return isinstance(value, str) and bool(value.strip())


def stale_reason(got, asked, written):
    """Why a board answer can't be used for the question asked now, or "" when it can."""
    if not isinstance(got, dict) or not asked:
        return "no question"
    if got.get("qid") is not None:
        if got.get("qid") != asked["qid"]:
            return "other question"
    # Boards that don't send the question id back: the file must be newer than the question.
    elif written < asked["created"]:
        return "written before the question"
    # The id says which question; the content still has to fit it.
    if asked["mode"] == "questions":
        answers = got.get("answers")
        if not isinstance(answers, dict) or not answers or not set(answers) <= asked["keys"]:
            return "answers a different question"
        if not all(filled(value) for value in answers.values()):
            return "empty answer"
    elif not filled(got.get("answer")):
        return "not a text answer"
    return ""


def board_answer():
    if not config['BOARD_SYNC']:
        return None
    try:
        written = os.path.getmtime(BA)
        with open(BA, encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return None
    why = stale_reason(got, ASKED, written)
    if why:
        log(f"{mode} board answer ignored: {why}")
        Path(BA).unlink(missing_ok=True)
        return None
    if ASKED.get("order"):
        got["answers"] = {str(i): got["answers"][q] for i, q in enumerate(ASKED["order"]) if q in got["answers"]}
    return got


def own_file(path):
    """POSIX: open path in the shared temp folder for appending only if it is our own regular file (or new).
    Another account could leave a FIFO (open would wait forever), a symlink or its own file at this fixed name.
    Returns a file descriptor, or None."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid():
            return fd
    except OSError:
        pass
    os.close(fd)
    return None


def own_entry(path):
    """POSIX: path is our own regular file, not a symlink or another account's entry (Windows: True)."""
    if os.name == "nt":
        return True
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()


@contextmanager
def log_lock():
    """One lock for every log writer: this hook, the Windows popups (ask_popup_log.ps1) and other hooks.
    Yields False when the lock can't be had in 2 s; the line is then dropped rather than risk a race."""
    if sys.platform == "win32":
        k = ctypes.windll.kernel32
        k.CreateMutexW.restype = ctypes.c_void_p
        handle = k.CreateMutexW(None, False, "Local\\AskMePopupLog_v1")
        if not handle:
            yield False
            return
        try:
            got = k.WaitForSingleObject(ctypes.c_void_p(handle), 2000) in (0, 0x80)  # Signaled or abandoned.
            try:
                yield got
            finally:
                if got:
                    k.ReleaseMutex(ctypes.c_void_p(handle))
        finally:
            k.CloseHandle(ctypes.c_void_p(handle))
        return
    import fcntl
    fd = own_file(LOG + ".lock")
    if fd is None:
        yield False
        return
    with os.fdopen(fd, "a") as lock:
        until = time.monotonic() + 2  # Same limit as the Windows mutex: never hold up a popup for a log line.
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > until:
                    yield False
                    return
                time.sleep(.02)
        try:
            yield True
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


LOG_LINE_MAX = 4096  # Bytes; a longer message (an error text from a command, say) is cut.


def log(m):
    try:
        text = (time.strftime("%H:%M:%S") + " hook " + str(m)).replace("\r", " ").replace("\n", " ")
        line = text.encode("utf-8", "replace")[:LOG_LINE_MAX].decode("utf-8", "ignore").encode("utf-8")
        line += os.linesep.encode()
        with log_lock() as locked:
            if not locked:
                return
            try:
                size = os.path.getsize(LOG)
            except OSError:
                size = 0  # No log yet.
            if size and size + len(line) > LOG_MAX:
                if not own_entry(LOG) or (os.path.lexists(LOG + ".1") and not own_entry(LOG + ".1")):
                    return  # Another account's entry at the shared name: never move it or over it.
                try:
                    os.replace(LOG, LOG + ".1")
                except OSError:
                    return  # Can't make room: drop the line so the two files never pass twice the limit.
            if os.name == "nt":
                with open(LOG, "ab") as f:
                    f.write(line)
            else:
                fd = own_file(LOG)
                if fd is not None:
                    with os.fdopen(fd, "ab") as f:
                        f.write(line)
    except Exception:
        pass  # A log line must never stop the hook or the popup.


def idle_sec():
    if sys.platform == "darwin":
        try:
            result = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True,
                                    text=True, timeout=3)
            match = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', result.stdout)
            return int(match[1]) / 1_000_000_000 if match else 0
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return 0
    if sys.platform == "linux":
        if not os.environ.get("DISPLAY"):
            return 0
        display = None
        try:
            x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
            xss = ctypes.CDLL(ctypes.util.find_library("Xss") or "libXss.so.1")
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            x11.XDefaultRootWindow.restype = ctypes.c_ulong
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            xss.XScreenSaverAllocInfo.restype = ctypes.c_void_p
            xss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
            xss.XScreenSaverQueryInfo.restype = ctypes.c_int
            x11.XFree.argtypes = [ctypes.c_void_p]
            display = x11.XOpenDisplay(None)
            if not display:
                return 0
            info = xss.XScreenSaverAllocInfo()
            if not info:
                return 0
            try:
                if not xss.XScreenSaverQueryInfo(display, x11.XDefaultRootWindow(display), info):
                    return 0
                # XScreenSaverInfo: window, state, kind, since, idle (milliseconds).
                class Info(ctypes.Structure):
                    _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int),
                                ("kind", ctypes.c_int), ("since", ctypes.c_ulong),
                                ("idle", ctypes.c_ulong)]
                return ctypes.cast(info, ctypes.POINTER(Info)).contents.idle / 1000
            finally:
                x11.XFree(info)
        except (OSError, AttributeError, ValueError):
            return 0
        finally:
            if display:
                x11.XCloseDisplay(display)
    class LII(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    li = LII(); li.cbSize = ctypes.sizeof(LII)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
        return 0
    return ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000


def project_name(cwd=None):
    """누가 물었는지: Orca 봇이면 봇 이름, 아니면 저장소(워크스페이스) 폴더 이름."""
    cwd = (data.get("cwd", "") if cwd is None else cwd).rstrip("\\/")
    parts = re.split(r"[\\/]", cwd)
    low = [x.lower() for x in parts]
    for i in range(len(low) - 2):
        if low[i] == ".orca" and low[i + 1] == "bots":
            bot = os.sep.join(parts[:i + 3])
            try:
                with open(os.path.join(bot, "bot.json"), encoding="utf-8") as f:
                    name = (json.load(f).get("name") or "").strip()
                if name:
                    return name
            except (OSError, ValueError):
                pass
            try:
                with open(os.path.join(bot, "SOUL.md"), encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("# "):
                            return line[2:].strip()
            except OSError:
                pass
            return parts[i + 2]
    d = cwd
    while d:
        g = os.path.join(d, ".git")
        if os.path.isdir(g):
            return os.path.basename(d)
        if os.path.isfile(g):                     # git worktree: .git 파일이 원래 저장소를 가리킨다
            try:
                with open(g, encoding="utf-8") as f:
                    m = re.match(r"gitdir:\s*(.+)", f.read().strip())
                if m:
                    gd = m.group(1).replace("\\", "/")
                    k = gd.lower().rfind("/.git/")
                    if k > 0:
                        return os.path.basename(gd[:k])
            except OSError:
                pass
            return os.path.basename(d)
        up = os.path.dirname(d)
        if up == d:
            break
        d = up
    return os.path.basename(cwd) or "Claude"


AV_COLORS = ["#f6e3a1", "#a8d8ea", "#c3e6a5", "#f7c5a8", "#d5c3f0", "#f4b6c2"]


def asker_color(cwd=None):
    """아바타 색: Orca 봇이면 bot.json avatarColor, 아니면 이름으로 정한 색."""
    cwd = (data.get("cwd", "") if cwd is None else cwd).rstrip("\\/")
    parts = re.split(r"[\\/]", cwd)
    low = [x.lower() for x in parts]
    for i in range(len(low) - 2):
        if low[i] == ".orca" and low[i + 1] == "bots":
            try:
                with open(os.path.join(os.sep.join(parts[:i + 3]), "bot.json"), encoding="utf-8") as f:
                    c = (json.load(f).get("avatarColor") or "").strip()
                if re.fullmatch(r"#[0-9a-fA-F]{3,8}", c):
                    return c
            except (OSError, ValueError):
                pass
    name = project_name(cwd)
    return AV_COLORS[sum(map(ord, name)) % len(AV_COLORS)]


def orca_exe():
    """Orca's CLI, for open_chat and terminal_tab."""
    return os.environ.get("ORCA_CLI_COMMAND") or (lifecycle.orca_cli() if os.name != "nt" else "") or "orca"


def terminal_tab(terminal):
    """The tab id of the terminal a hook names by its handle ("term_..."), from result.terminal.tabId of
    `orca terminal show`, or "" when that can't be told. One call of at most 5 seconds; never raises."""
    try:
        r = subprocess.run([orca_exe(), "terminal", "show", "--terminal", terminal, "--json"], capture_output=True,
                           timeout=5, creationflags=NO_WINDOW if os.name == "nt" else 0)
        j = json.loads(r.stdout.decode("utf-8", "replace"))
        tab = j.get("result", {}).get("terminal", {}).get("tabId") if not r.returncode and j.get("ok", True) else None
    except Exception as error:
        log(f"{mode} terminal tab not known: {error!r}")
        return ""
    return tab if isinstance(tab, str) else ""


def asker(chat):
    """What shows the one that asked in Orca (orca_tab.asker), worked out once for each popup. With no chat id, an
    agent in a terminal is known by its tab: a hook's own ORCA_TAB_ID; for "ask", the worker's terminal handle, or the
    tab OpenCode gave (the popup's own environment is the worker's or OpenCode's, not the terminal's)."""
    tab = ""
    if not orca_tab.usable(chat):
        if mode != "ask":
            tab = os.environ.get("ORCA_TAB_ID", "")
        elif data.get("terminal") and not data.get("tab"):  # OpenCode gives both: its tab needs no call to Orca.
            tab = terminal_tab(str(data["terminal"]))
        else:
            tab = data.get("tab") or ""
    try:
        return orca_tab.asker(chat, tab)
    except Exception as error:
        log(f"{mode} asker not known: {error!r}")
        return frozenset()


ROOM_ORCA = (1, 4, 324)  # The first Orca whose "bot chats open" opens a group room for its member chat.


def opens_rooms():
    """Whether the running Orca is new enough to open a group room (ROOM_ORCA). One call of at most 5 seconds; False
    when its version can't be told, as an older one would open the bot's own chat instead. Never raises."""
    try:
        r = subprocess.run([orca_exe(), "status", "--json"], capture_output=True, timeout=5,
                           creationflags=NO_WINDOW if os.name == "nt" else 0)
        version = json.loads(r.stdout.decode("utf-8", "replace"))["result"]["runtime"]["appVersion"]
        return tuple(map(int, re.match(r"(\d+)\.(\d+)\.(\d+)", version).groups())) >= ROOM_ORCA
    except Exception as error:
        log(f"{mode} Orca version not known: {error!r}")
        return False


TERMINAL_CLOSED = ("terminal_exited", "terminal_handle_stale")  # The CLI's error codes for a terminal that is gone.


def open_chat(sid, cwd, terminal=""):
    """Show the chat a question came from in Orca. Returns "" or why it could not be opened."""
    exe = orca_exe()

    def run(*args):
        r = subprocess.run([exe, *args, "--json"], capture_output=True, timeout=15,
                           creationflags=NO_WINDOW if os.name == "nt" else 0)
        try:
            j = json.loads(r.stdout.decode("utf-8", "replace"))
        except ValueError:
            j = {}
        if r.returncode or not j.get("ok", True):
            error = j.get("error") or {}
            if args[:2] == ("terminal", "switch") and error.get("code") in TERMINAL_CLOSED:
                log(f"{mode} terminal switch: {error['code']}")
                raise OSError(ask_config.LABELS[ask_config.load()[0]["LANGUAGE"]]["terminal_closed"])
            raise OSError(error.get("message") or
                          ask_config.error_text("orca_exit", command=args[0], code=r.returncode))
        return j.get("result") or {}

    try:
        sid = sid.removeprefix("orca_session_id:")
        if terminal:  # An agent in a terminal that Orca has no chat id for yet.
            run("terminal", "switch", "--terminal", terminal)
            return ""
        if not sid:
            raise OSError(ask_config.error_text("not_from_orca"))
        if sid.startswith(orca_tab.GROUP_CHAT):
            # A bot group room's hidden member chat. Orca shows it nowhere, so its bot comes from the room's record,
            # by id. An older Orca, or any once the room is gone, opens the bot's own chat instead: then only say
            # where to answer. The popup window already brought Orca forward.
            member = orca_tab.member_of(sid)
            if member and isinstance(member[1], str) and opens_rooms():
                run("bot", "chats", "open", sid, "--bot", member[1], "--focus")
                return ""
            return ask_config.LABELS[ask_config.load()[0]["LANGUAGE"]]["room_open"]
        if re.search(r"[\\/]\.orca[\\/]bots[\\/][^\\/]", cwd, re.IGNORECASE):
            # A bot's home is a folder workspace, which "worktree activate" refuses. This also reopens a closed chat.
            run("bot", "chats", "open", sid, "--bot", project_name(cwd), "--focus")
        else:
            place = (run("agent", "show", f"orca_session_id:{sid}").get("places") or [{}])[0]
            terminal = place.get("terminalHandle") or place.get("terminal") or place.get("handle")
            if terminal and place.get("kind") == "terminal":
                run("terminal", "switch", "--terminal", str(terminal))
            elif str(place.get("worktreeId")).startswith("folder:") and place.get("workspace"):
                run("bot", "chats", "open", sid, "--bot", place["workspace"], "--focus")  # See above.
            elif place.get("worktreeId"):
                run("worktree", "activate", "--worktree", f"id:{place['worktreeId']}")
            else:
                raise OSError(ask_config.error_text("chat_gone"))
    except (OSError, subprocess.TimeoutExpired) as error:
        log(f"{mode} open chat: {error}")
        if isinstance(error, subprocess.TimeoutExpired) and ask_config.load()[0]["LANGUAGE"] == "ko":
            return ask_config.error_text("orca_timeout", "ko")
        return str(error)
    return ""


def front_exe():
    """맨 앞 창의 실행 파일 이름(소문자). 알 수 없으면 ''."""
    if sys.platform == "linux":
        if not os.environ.get("DISPLAY"):
            return ""
        try:
            active = subprocess.run(["xprop", "-root", "_NET_ACTIVE_WINDOW"],
                                    capture_output=True, text=True, timeout=3)
            window = re.search(r"window id #\s*(0x[0-9a-fA-F]+)", active.stdout)
            if not window or int(window[1], 16) == 0:
                return ""
            owner = subprocess.run(["xprop", "-id", window[1], "_NET_WM_PID"],
                                   capture_output=True, text=True, timeout=3)
            pid = re.search(r"_NET_WM_PID\([^)]*\)\s*=\s*(\d+)", owner.stdout)
            if not pid:
                return ""
            name = Path("/proc", pid[1], "comm").read_text(encoding="utf-8").strip().lower()
            return "orca" if name == "orca-ide" else name  # Orca's program name on Linux.
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return ""
    if sys.platform == "darwin":
        try:
            front = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=3)
            identifier = front.stdout.strip()
            if front.returncode or not identifier:
                return ""
            # Some versions omit the second 0x in the reported ASN.
            identifier = re.sub(r"^(ASN:0x[0-9a-f]+-)([0-9a-f]+):$", r"\g<1>0x\2:",
                                identifier, flags=re.IGNORECASE)
            info = subprocess.run(["lsappinfo", "info", "-only", "name", identifier],
                                  capture_output=True, text=True, timeout=3)
            if info.returncode:
                return ""
            match = re.search(r'(?:"LSDisplayName"|name)\s*=\s*"([^"\r\n]+)"',
                              info.stdout, re.IGNORECASE)
            return match[1].casefold() if match else ""
        except (OSError, subprocess.TimeoutExpired):
            return ""
    try:
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        h = u.GetForegroundWindow()
        if not h:
            return ""
        pid = ctypes.c_ulong(0)
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if not pid.value:
            return ""
        k.OpenProcess.restype = ctypes.c_void_p
        ph = k.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not ph:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = ctypes.c_ulong(len(buf))
            if not k.QueryFullProcessImageNameW(ctypes.c_void_p(ph), 0, buf, ctypes.byref(n)):
                return ""
            return os.path.basename(buf.value).lower()
        finally:
            k.CloseHandle(ctypes.c_void_p(ph))
    except Exception:
        return ""


def started(live_id):
    """An answer was started in the popup (an option picked, words typed, an image pasted): the same markers as
    live.protected, read without leaving the hold that would mark a normal answer as late."""
    return live.path(live_id, "typing").exists() or live.path(live_id, "hold").exists()


def orca_in_front(front=None):
    """Orca is the front window. front_exe() gives orca.exe on Windows, Orca on macOS and orca on Linux."""
    return re.sub(r"(?i)\.exe$", "", front_exe() if front is None else front) == "orca"


def orca_front_known():
    """orca_in_front(), or None when the front window can't be told: not knowing is not having been in another app."""
    front = front_exe()
    return orca_in_front(front) if front else None


def other_chat_open(front, places):
    """Orca is in front and the place that asked (asker: its chat, its group room or thread, its terminal) is surely
    not on screen, and the switch (ORCA_OTHER_CHATS) says to ask then. This alone decides while Orca is in front; Orca
    is never on the app list (ask_config.without_orca). One read of Orca's record (orca_tab.on_screen). On screen are
    only other places or tabs that show none (a file, a browser): the popup appears. The place that asked in any group
    of a split screen, nothing in Orca that shows it, and anything not known (a record that can't be read or has
    another shape, a room or terminal tab not found, the floating panel) keep it back. With the switch off, it always
    stays."""
    if not config["ORCA_OTHER_CHATS"] or not orca_in_front(front):
        return False
    try:
        return orca_tab.on_screen(places) is False
    except Exception as error:
        log(f"{mode} open chat not known: {error!r}")
        return False


def watch_later(find, elsewhere):
    """A list that holds None until find() has given the places (find may wait seconds for Orca's CLI), then their
    Watch. elsewhere: another app was in front when the popup appeared, so the user was seen elsewhere (Watch.left)
    even if they are back in Orca by the time the places are known."""
    found = [None]

    def look():
        watch = orca_tab.Watch(find(), orca_front_known)
        watch.left = elsewhere
        found[0] = watch
    threading.Thread(target=look, daemon=True).start()
    return found


def ui_page(spec):
    """WebView2판 창 HTML 한 장: ask_ui.html에 spec(본문·질문은 HTML로 바꿔서)을 넣는다."""
    import ask_md
    d = {k: spec.get(k) for k in ("mode", "who", "color", "test", "_test", "labels", "language", "form", "fold", "away_sec", "agent", "view", "indexed") if spec.get(k) is not None}
    if spec.get("mode") == "text":
        d["html"] = ask_md.to_html(spec.get("text") or "", spec["labels"]["visual"])
        d["bottom"] = True
    elif spec.get("mode") == "questions":
        d["questions"] = [{"question": q.get("question") or "", "header": q.get("header") or "",
                           "multiSelect": bool(q.get("multiSelect")),
                           "html": ask_md.to_html(q.get("question") or "", spec["labels"]["visual"]),
                           "options": [{"label": o.get("label") or "",
                                        "dhtml": ask_md.inline(o.get("description") or "")}
                                       for o in q.get("options") or []]}
                          for q in spec.get("questions") or []]
    js = json.dumps(d, ensure_ascii=False).replace("</", "<\\/")
    with open(os.path.join(HERE, "ask_ui.html"), encoding="utf-8") as f:
        page = f.read().replace("__SPEC__", js)
    try:                                     # Orca 채팅과 같은 Geist 글꼴을 data URL로 넣음(2026-11-29)
        import base64
        with open(os.path.join(HERE, "Geist-Variable.woff2"), "rb") as g:
            font = "data:font/woff2;base64," + base64.b64encode(g.read()).decode()
    except OSError:
        font = "about:blank"                 # 글꼴 파일이 없으면 Segoe UI·맑은 고딕으로
    return page.replace("__GEIST__", font)


def ui_spec(spec):
    """창에 넘길 spec: 마크다운을 HTML(본문)과 기호 뺀 글(라벨)로 바꿔 붙인다. 보드에는 원래 spec이 간다."""
    try:
        import ask_md
    except Exception as e:
        log(f"{mode} ask_md import {e!r}")
        return spec
    try:
        out = dict(spec)
        try:
            out["page"] = ui_page(spec)
        except Exception as e:
            log(f"{mode} ui_page {e!r}")
        if spec.get("mode") == "text" and spec.get("text"):
            out["html"] = ask_md.page(spec["text"], font_px=14, missing_visual=spec["labels"]["visual"])
        if spec.get("questions"):
            qs = []
            for q in spec["questions"]:
                q = dict(q)
                t = q.get("question") or ""
                if ask_md.has_blocks(t):
                    q["_html"] = ask_md.page(t, bg="#1e1e1e", font_px=15, pad="0", bold=True, missing_visual=spec["labels"]["visual"])
                else:
                    q["_plain"] = ask_md.plain(t)
                q["options"] = [dict(o, _plain=ask_md.plain(o.get("description") or "")) for o in q.get("options") or []]
                qs.append(q)
            out["questions"] = qs
        return out
    except Exception as e:
        log(f"{mode} ask_md {e!r}")
        return spec



def run_ui(spec, session=None, live_id=None):
    global no_x11, x11_lost
    no_x11, x11_lost = "", False  # Each window says for itself: the settings window opens test popups again after one refused.
    deadline = time.monotonic() + spec["wait_sec"] + 60
    with ExitStack() as cleanup, tempfile.TemporaryDirectory(prefix="claude_ask_") as directory:
        if live_id:
            live.clear_typing(live_id)  # Ignore markers left by a popup that is no longer running.
            cleanup.callback(live.clear_typing, live_id)
        sp, op = Path(directory, "spec.json"), Path(directory, "out.json")
        uspec = ui_spec({**spec, "fold": True} if live_id else spec)
        find_places = uspec.pop("find_places", None)  # Only for here: the window's file is JSON.
        elsewhere = uspec.pop("elsewhere", False)  # Only for here too.
        uspec["draft_dir"] = spec.get("attach_dir", "")  # Where an unsent draft is kept if the time runs out.
        uspec["restore"] = str(Path(directory, "restore.json"))
        uspec["board_draft"] = str(Path(directory, "board_draft"))
        if os.name != "nt":
            uspec["owner_pid"] = os.getpid()
        elif session:
            uspec["owner_event"] = session.lifetime
        if live_id:
            uspec["typing"] = str(live.path(live_id, "typing"))
            uspec["fold"] = str(live.path(live_id, "min"))
            uspec["unfold"] = str(live.path(live_id, "open"))
            uspec["place"] = str(live.path(live_id, "place"))
        if sys.platform == "linux":
            # The GTK window writes "ok" here once its page shows: then there is a screen after all, and the panel's
            # "no screen" warning (worker/main.mjs) goes away.
            uspec["screen_state"] = str(ask_config.LIVE / SCREEN_STATE)
        sp.write_text(json.dumps(uspec, ensure_ascii=False), encoding="utf-8")
        uis = [UI]
        if os.name != "nt":
            if sys.platform == "darwin":
                uis = [os.path.join(HERE, "ask_popup_mac.js")]
            else:
                uis = [os.path.join(HERE, "ask_popup_gtk.py")]
        elif uspec.get("page") and Path(UI_WV).is_file() and Path(HERE, "wv2").is_dir():
            uis.insert(0, UI_WV)
        protected = False
        closed_at = None
        # The user came back to Orca and opened the chat, room or terminal that asked: the popup closes as for "Answer
        # in the app", unless an answer was started in it. Coming back, not being there already (orca_tab.Watch). Only
        # popups from Orca; never settings or the preview.
        back = orca_tab.Watch(spec.get("places"), orca_front_known) if session and live_id and spec.get("places") else None
        if back and elsewhere:
            # The record said so as the popup appeared, even if the user was just back and Orca had not written that yet
            # (it writes a change of view up to 0.2 s later): the watch's own first read may already find the chat.
            back.left = True
        late = None  # The same watch, once find_places has found the places beside the open window.

        def should_close():
            nonlocal protected, closed_at
            if not session or not session.cancelled():
                return False
            if not live_id:
                return True
            if closed_at is None:
                closed_at = time.monotonic()
            if protected or live.protected(live_id):
                protected = True
                return False
            return time.monotonic() - closed_at >= 0.6

        for ui in uis:
            if should_close():
                return None
            with tempfile.TemporaryFile() as errors:
                if os.name == "nt":
                    command = ["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                               "-WindowStyle", "Hidden", "-File", ui, str(sp), str(op)]
                elif sys.platform == "darwin":
                    command = ["/usr/bin/osascript", "-l", "JavaScript", ui, str(sp), str(op)]
                else:
                    python = "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else "python3"
                    command = [python, ui, str(sp), str(op)]
                with subprocess.Popen(
                    command, stdout=subprocess.DEVNULL, stderr=errors,
                    creationflags=NO_WINDOW if os.name == "nt" else 0,
                ) as process:
                    try:
                        if find_places and session and live_id and late is None:
                            late = watch_later(*find_places)
                        touched = 0
                        while process.poll() is None and time.monotonic() < deadline:
                            if live_id and live.path(live_id, "hold").exists():
                                protected = True
                            if live_id and time.monotonic() - touched > 5:
                                touched = time.monotonic()
                                live.touch(live_id)  # Tells the plugin this popup's hook is still the one running.
                            if should_close():
                                log(f"{mode} closed after app reply")
                                return None
                            back = back or late and late[0]
                            # Looked at again after back(): asking for the front window can take seconds, and an
                            # answer may have been started meanwhile.
                            # A result already written (sent during back()) is read, not thrown away.
                            if (back and not protected and not started(live_id) and back.back() and not started(live_id)
                                    and not op.exists()):
                                process.kill()  # First, so that nothing is written after the read below.
                                process.wait()
                                try:  # Written since the look above: read, unless the kill cut it short.
                                    got = json.loads(op.read_text(encoding="utf-8-sig"))
                                except (OSError, ValueError):
                                    log(f"{mode} closed: its chat is open in Orca")
                                    return None
                                if live.path(live_id, "hold").exists():
                                    got["_late"] = True
                                return got
                            got = board_answer() if session and not spec.get("view") else None
                            if isinstance(got, dict) and got:
                                log(f"{mode} board answer")
                                Path(uspec["board_draft"]).touch()
                                until = min(deadline, time.monotonic() + 10)
                                while process.poll() is None and not op.exists() and time.monotonic() < until:
                                    time.sleep(.025)
                                if op.exists():
                                    try:
                                        got["draft"] = json.loads(op.read_text(encoding="utf-8-sig")).get("draft", "")
                                    except (OSError, ValueError):
                                        pass
                                    try:
                                        process.wait(timeout=1)  # Let WebView2 release the draft's window cleanly.
                                    except subprocess.TimeoutExpired:
                                        pass
                                return {**got, "_board": True}
                            time.sleep(0.025 if closed_at is not None and not protected else 0.1)
                    finally:
                        if process.poll() is None:
                            process.kill()  # Uses the original process handle, never a recorded PID.
                            process.wait()
                errors.seek(0)
                err = errors.read().decode('utf-8', 'replace')
                log(f"{mode} ui {Path(ui).name} exit={process.returncode} out={op.exists()} err={err[:300]!r}")
                if sys.platform == "linux":
                    screen_after(screen_refusal(process.returncode, err))
            if op.exists():
                got = json.loads(op.read_text(encoding="utf-8-sig"))
                if protected or live_id and live.path(live_id, "hold").exists():
                    got["_late"] = True
                return got
            if os.name != "nt" and process.returncode == 3 and Path(uspec["restore"]).is_file():
                draft = save_restore(spec, Path(uspec["restore"]))
                if draft:
                    return {"draft": draft}
            if process.returncode == 3 and Path(uspec["restore"]).exists():
                protected = True
            if should_close():
                return None
            if process.returncode != 3 or time.monotonic() >= deadline:
                break
    return None


def save_restore(spec, source):
    """Keep an unsent draft if a POSIX window cannot recover."""
    if not spec.get("attach_dir"):
        return ""
    try:
        restored = json.loads(source.read_text(encoding="utf-8-sig"))
        if not isinstance(restored, dict):
            return ""
        text = str(restored.get("text") or "")
        fields = restored.get("fields") or []
        images = restored.get("images") or []
        if not text and not fields and not images:
            return ""
        folder = Path(spec["attach_dir"])
        folder.mkdir(parents=True, exist_ok=True)
        name = "draft_" + time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8] + ".txt"
        destination = folder / name
        content = "\n".join(part for part in (spec.get("who", ""), text,
                            json.dumps(fields, ensure_ascii=False, indent=2) if fields else "",
                            "\n".join(map(str, images)) if images else "") if part)
        destination.write_text(content + "\n", encoding="utf-8-sig")
        return str(destination)
    except (OSError, ValueError, TypeError) as error:
        log(f"{mode} restore draft: {error!r}")
        return ""


SEND_SECONDS = 90


def send_to_chat(chat, text):
    """Put a popup answer in its Orca chat as the user's own message (`orca agent send`). "sent"; "unsent" when it
    surely did not go; "unknown" when that can't be told, so it must not go a second way."""
    exe = orca_exe()
    if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
        return "unsent"  # cmd.exe would read the text again.
    # "--text=...": a separate value that starts with "--" would be taken for a flag.
    command = [exe, "agent", "send", f"--id=orca_session_id:{chat}", f"--text={text}", "--json"]
    retry = []
    while True:
        try:
            # A file, not a pipe: on Windows the time limit would wait for every process still holding the pipe.
            with tempfile.TemporaryFile() as out:
                subprocess.run(command + retry, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,
                               timeout=SEND_SECONDS, creationflags=NO_WINDOW if os.name == "nt" else 0)
                out.seek(0)
                output = out.read()
        except subprocess.TimeoutExpired:
            return "unknown"
        except (OSError, ValueError) as error:  # It never started.
            log(f"{mode} agent send not run: {error!r}")
            return "unsent"
        try:
            reply = json.loads(output.decode("utf-8", "replace"))
            if reply["ok"]:
                return "sent" if reply["result"]["status"] == "accepted" else "unknown"
            message = str(reply["error"]["message"])
            request = (reply["error"].get("data") or {}).get("orchestrationRequestId")
        except (ValueError, LookupError, TypeError, AttributeError):
            return "unknown"
        log(f"{mode} agent send: {message}")
        if "--retry-request" in message:  # The CLI can't tell whether the host took it.
            if retry or not request:
                return "unknown"
            retry = [f"--retry-request={request}"]  # Only replays that send, never sends twice.
        else:
            return "unsent" if not retry or "Nothing was sent" in message else "unknown"


def save_late_answer(spec, got):
    answer = got.get("answer")
    if answer is None and not got.get("answers"):
        return ""
    names = {str(i): q.get("question") for i, q in enumerate(spec.get("questions") or [])} if spec.get("indexed") else {}
    text = (str(answer) if answer is not None else
            "\n".join(f"Q: {names.get(key, key)}\n{value}" for key, value in got["answers"].items()))
    asked = ("\n".join(q.get("question") or "" for q in spec.get("questions") or [])
             if spec.get("mode") == "questions" else spec.get("text") or "")
    try:
        folder = Path(spec["attach_dir"])
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{time.time_ns() // 1_000_000 % 1000:03d}"
        dest = folder / f"draft_{stamp}.txt"
        dest.write_text(f"{spec['who']}\n\n{asked}\n\n---\n{text}\n", encoding="utf-8-sig")
        return str(dest)
    except OSError as exc:
        log(f"{mode} late answer save: {exc!r}")
        return ""


def away_supported():
    """Whether the popup can tell you're away. XWayland on Linux has no XScreenSaver extension, so there it can't,
    and the popup neither closes for it nor says it will."""
    if sys.platform != "linux":
        return True
    try:
        from ask_popup_gtk import X11Idle
        X11Idle().close()
        return True
    except (ImportError, RuntimeError, OSError):
        return False


def popup_spec(cfg, spec, who, color, away=True):
    """Everything the popup window needs besides the question itself."""
    labels = ask_config.LABELS[cfg["LANGUAGE"]]
    focus = re.sub(r"(?i)\.exe$", "", cfg["FOCUS_APP"].strip())
    if spec.get("view"):
        # An older Orca can't open a group room (open_chat): the button then only brings Orca forward, as it says.
        room = spec.get("room")
        labels = labels | {"skip": labels["open_orca" if room else "go"], "question": labels["room" if room else "view"]}
        if room:
            focus = "Orca"  # The button says Orca, whatever FOCUS_APP is; each window raises it by its own name.
    return {
        "title": f"{who} · {labels['question']}", "who": who, "color": color,
        "labels": labels, "language": cfg["LANGUAGE"], "wait_sec": cfg["WAIT_SEC"],
        "away_sec": cfg["AWAY_SEC"] if away and cfg["AWAY_SEC"] and away_supported() else 0, "focus_app": focus,
        "attach_dir": str(ask_config.attach_path(cfg["ATTACH_DIR"])), **spec,
    }


def show(spec, session, away=True):
    sid = data["session_id"]
    if away and config["IDLE_SKIP"] and idle_sec() > config["IDLE_SKIP"]:
        log(f"{mode} skipped after inactivity")
        board_put(spec, False)
        return None
    chat =data.get("chat") if mode == "ask" else os.environ.get("ORCA_AGENT_SESSION_ID", "")
    front = front_exe()
    in_orca = orca_in_front(front)
    # Orca in front is the switch's alone (other_chat_open); the app list is for the other apps.
    # What shows the one that asked in Orca: worked out once, only for a popup that may appear. With another app in
    # front it doesn't decide whether to appear, so the window opens first and run_ui works it out beside it.
    places = None
    if in_orca:
        places = asker(chat) if config["ORCA_OTHER_CHATS"] else frozenset()
        if places and mode == "ask" and not orca_tab.usable(chat) and data.get("terminal"):
            # `orca terminal show` can take seconds: the user may be in another app by now. Not known is not that.
            front = front_exe() or front
            in_orca = orca_in_front(front)
    if in_orca:
        skip = not other_chat_open(front, places)
    else:
        skip = front in {name.casefold() for name in config["SKIP_FRONT"]}
    if skip:
        log(f"{mode} skipped {'while Orca is in front' if in_orca else 'in configured foreground app'}")
        board_put(spec, False)
        return None
    if config["SKIP_FRONT"] or in_orca:
        log(f"{mode} showing, foreground app: {front or 'unknown'}")
    terminal = data.get("terminal") or ""  # Where the button and the panel's list go when there is no chat id.
    if mode != "ask" and not orca_tab.usable(chat):
        # A hook in a terminal knows that terminal's handle. With a chat id the handle isn't the chat's own place, and
        # in "ask" the environment is the worker's.
        terminal = terminal or os.environ.get("ORCA_TERMINAL_HANDLE", "")
    spec = popup_spec(config, spec, data.get("who") or project_name(), asker_color(), away)
    # run_ui closes the popup when the user opens what shows the one that asked in Orca.
    spec["places"] = sorted(map(list, places or ()))
    board_put(spec, not spec.get("view"))
    past = live.remember(spec, spec["who"], chat or "", data["cwd"], terminal)
    live.put(sid, spec, spec["who"])
    got, why = None, ""
    try:
        # With Orca in front it appears only when Orca's record says the user is elsewhere in Orca (other_chat_open).
        shown = ({**spec, "elsewhere": in_orca} if places is not None else
                 {**spec, "find_places": (lambda: asker(chat), bool(front))})
        got = run_ui(shown, session, live_id=sid)
        if got and not got.get("_board") and (got.pop("_late", False) or session.cancelled() or live.path(sid, "hold").exists()):
            saved = save_late_answer(spec, got)
            if saved:
                got["draft"] = saved
        if got and got.get("skip") and spec["focus_app"].casefold() in ask_config.ORCA_APPS and not session.cancelled():
            why = open_chat(chat or "", data["cwd"], terminal)  # The window itself already brought Orca to the front.
    finally:
        board_clear()
        live.remove(sid)
        if past and got and got.get("draft"):
            live.keep_draft(past, got["draft"])
    if why == ask_config.LABELS[config["LANGUAGE"]]["terminal_closed"]:
        tell(spec["who"], spec["color"], why)
    return got


def tell(who, color, why):
    """Says why "Answer in the app" opened nothing, in a popup of its own with one button that only closes it."""
    labels = ask_config.LABELS[config["LANGUAGE"]]
    run_ui(popup_spec(config, {"mode": "text", "view": True, "text": why, "focus_app": "",
                               "title": f"{who} · {labels['not_opened']}",
                               "labels": labels | {"skip": labels["close"], "question": labels["not_opened"]}},
                      who, color, away=False))


def settings_spec(values, language, claude_settings, notice=None, errors=None):
    """Spec for the settings window in ask_ui.html (or the Windows Forms fallback)."""
    import ask_settings
    labels = ask_config.LABELS[language]
    text = ask_settings.TEXT[language]
    webview = Path(UI_WV).is_file() and Path(HERE, "wv2").is_dir()
    apps = ask_settings.visible_apps()
    return {
        "mode": "settings", "title": text["title"], "who": "Ask Me", "color": "#ffd23f",
        "labels": labels, "language": language, "wait_sec": 6 * 3600, "away_sec": 0,
        "form": {
            "text": text, "values": values, "errors": errors or {}, "notice": notice,
            "languages": ask_settings.LANGUAGES, "saved": ask_settings.to_form(ask_config.load()[0]),
            "hooks": ask_settings.hooks(claude_settings, language), "apps": ask_config.without_orca(apps), "focus_apps": apps,  # Orca is left out of the skip list only.
            "resolved": str(ask_config.attach_path(values.get("ATTACH_DIR") or ".")),
            "webview": text["webview_other" if sys.platform != "win32" else "webview_ok" if webview else "webview_no"],
        },
    }


def test_popup(raw, language):
    """Open a test popup with the values typed in the settings window. Returns the result line."""
    import ask_settings
    text = ask_settings.TEXT[language]
    cfg = ask_settings.from_form(raw, language)
    spec = popup_spec(cfg, {"mode": "questions", "test": True, "questions": [{
        "header": text["test_header"], "question": text["test_q"], "multiSelect": False,
        "options": [{"label": text["test_a"], "description": text["test_a_desc"]},
                    {"label": text["test_b"], "description": text["test_b_desc"]}]}]},
        "Ask Me", "#ffd23f", away=False)
    got = run_ui(spec) or {}
    if no_x11:
        return no_x11_notice(once=False)
    if got.get("skip"):
        return text["test_skip"].format(app=spec["focus_app"]) if spec["focus_app"] else text["test_skip_none"]
    if got.get("answers"):
        return text["test_sent"].format(answer=next(iter(got["answers"].values())))
    return text["test_closed"]


def settings_action(got, claude_settings):
    """Apply one action from the settings window. Returns (done, next window state)."""
    import ask_settings
    raw = got.get("values") if isinstance(got.get("values"), dict) else {}
    language = raw.get("LANGUAGE") if raw.get("LANGUAGE") in ask_config.LABELS else config["LANGUAGE"]
    action = got.get("settings")
    state = {"values": raw, "language": language}
    try:
        if action == "save":
            ask_config.save_values(ask_settings.from_form(raw, language))
            ask_settings.set_paused(raw.get("OFF") is True)
            log(f"{mode} saved {ask_config.LOCAL}")
            return True, state
        if action in ("install", "uninstall"):
            kind, line, detail = ask_settings.change_hooks(claude_settings, action == "install", language)
            return False, {**state, "notice": {"kind": kind, "text": line, "detail": detail}}
        if action == "test":
            line = test_popup(raw, language)
            return False, {**state, "notice": {"kind": "error" if no_x11 else "ok", "text": line}}
    except ask_config.SettingError as error:
        text = ask_settings.TEXT[language]
        return False, {**state, "errors": error.errors,
                       "notice": {"kind": "error", "text": text["err_fix"]}}
    except OSError as error:
        why = ask_settings.TEXT[language]["failed"].format(error=error)
        return False, {**state, "notice": {"kind": "error", "text": why}}
    return True, state


def edit_settings(error, claude_settings):
    import ask_settings
    language = config["LANGUAGE"]
    state = {"values": ask_settings.to_form(config), "language": language}
    if error:
        state["notice"] = {"kind": "error", "text": ask_settings.TEXT[language]["err_load"].format(error=error)}
    while True:
        spec = settings_spec(state["values"], state["language"], claude_settings,
                             state.get("notice"), state.get("errors"))
        got = run_ui(spec)
        if not got or "settings" not in got:
            return 0
        done, state = settings_action(got, claude_settings)
        if done:
            return 0


def skipped_folder(cwd, entries):
    """A full path skips that folder and its subfolders; part of a name skips every path containing it."""
    if os.name != "nt":
        here = os.path.normpath(cwd) if cwd else ""
        return any((here == os.path.normpath(entry) or
                    here.startswith(os.path.normpath(entry).rstrip("/") + "/"))
                   if os.path.isabs(entry) else entry in here
                   for entry in entries if entry.strip())
    def norm(path):
        return ntpath.normcase(ntpath.normpath(path.strip()))
    here = norm(cwd) if cwd.strip() else ""
    for entry in entries:
        if re.match(r"^(?:[A-Za-z]:[\\/]|[\\/]{2})", entry.strip()):
            folder = norm(entry).rstrip("\\")
            if here == folder or here.startswith(folder + "\\"):
                return True
        elif entry.strip() and norm(entry) in here:
            return True
    return False


def skip_words(text):
    """The question has one of the words chosen in the settings: it stays in the app."""
    if config["SKIP_WORDS_ON"] and has_word(text, config["SKIP_WORDS"]):
        log(f"{mode} skipped for a word in the question")
        return True
    return False


def ask_for_agent(session):
    """A question from another agent: {agent, who, chat, terminal, tab, cwd, reply, questions}. With reply the answers
    go to stdout, one list of texts per question; without it the popup only shows the question and leads to the chat."""
    qs = [q for q in data.get("questions") or [] if isinstance(q, dict) and filled(q.get("question"))]
    if not qs or skip_words(" ".join(q["question"] for q in qs)):
        return 0
    reply = data.get("reply") is True
    got = show({"mode": "questions", "questions": qs, "agent": str(data.get("agent") or ""),
                "view": not reply, "indexed": reply}, session) or {}
    answers, picked = got.get("answers"), got.get("picked") or {}
    if not reply or not answers:
        return 0
    sys.stdout.write(json.dumps({"answers": [as_list(answers.get(str(i)), picked.get(str(i)), q) for i, q in enumerate(qs)]},
                                ensure_ascii=False))
    return 0


def as_list(answer, picked, question):
    """Picked options stay separate entries when the answer is nothing but them."""
    picked = picked if isinstance(picked, list) else [picked] if picked else []
    known = [o.get("label") for o in question.get("options") or []]
    if picked and all(p in known for p in picked) and answer == ", ".join(picked):
        return picked
    return [answer] if filled(answer) else []


def handle(session_id):
    popup = PopupSession(session_id)
    close_dir = tempfile.gettempdir() if os.name == "nt" else live.posix_lock_dir()
    closed = Path(close_dir, "claude_ask_close_" + popup.name.rsplit("_", 1)[-1])
    # The plugin that set these hooks up was turned off: don't open anything until it runs again.
    if mode in ("pre", "stop", "ask") and lifecycle.inactive():
        return 0
    if mode != "ask":  # That one shows when Claude Code last called.
        ask_config.record_call(mode)
    if mode == "done":
        return 0
    if mode == "close":
        # Claude Code closes by hook on every message; only a question sent by Ask Me can still be on its way.
        if not data.get("hook_event_name"):
            closed.touch()
        if popup.cancel():
            closed.unlink(missing_ok=True)
            return 0
        live.remove(session_id)
        board_clear()
        return 0
    if skipped_folder(data.get("cwd", ""), config["SKIP_CWD"]):
        return 0
    if os.path.exists(os.path.join(HERE, "ask_popup.off")):
        return 0

    with popup as session:
        if session is None:
            log(f"{mode} duplicate popup ignored")
            return 0
        if mode == "ask" and closed.exists():
            closed.unlink(missing_ok=True)
            return 0
        if mode == "pre":
            ti = data.get("tool_input") or {}
            qs = ti.get("questions") or []
            if data.get("tool_name") != "AskUserQuestion" or not qs:
                return 0
            spec = {"mode": "questions", "questions": qs}
            if skip_words(" ".join(q.get("question") or "" for q in qs)):
                return 0
            if len({q.get("question") for q in qs}) < len(qs):
                # Claude Code takes answers keyed by the question's text, so one of two equal ones would be lost.
                log(f"{mode} equal question texts: left to Claude Code")
                return 0
            answers = (show(spec, session) or {}).get("answers")
            if answers:
                sys.stdout.write(json.dumps({"hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "permissionDecisionReason": "The user answered in Ask Me.",
                    "updatedInput": {**ti, "answers": answers},
                }}, ensure_ascii=False))
            elif no_x11_notice():
                sys.stdout.write(json.dumps({"systemMessage": no_x11_notice(once=False)}, ensure_ascii=False))
            return 0

        if mode == "ask":
            return ask_for_agent(session)

        board_clear()
        again = board_resend()
        if again and not session.cancelled():
            sys.stderr.write(f"사용자가 보드에서 다시 보낸 답: {again}\n"
                             f"앱에서도 보이게 이번 답 첫 줄에 '> 보드 답: {again}'를 적고 시작할 것.")
            return 2
        text = data.get("last_assistant_message")
        if data.get("stop_hook_active") or not isinstance(text, str) or not is_question(text):
            return 0
        if skip_words("\n".join(tail_lines(text))):
            return 0
        shown = text.strip()
        if len(shown) > 3000:
            shown = shown[-3000:]
            newline = shown.find("\n")
            shown = "…" + ("\n" + shown[newline + 1:] if 0 <= newline < 400 else shown)
        # A bot group room's member chat runs a reply typed here in that hidden chat only, and the room never sees
        # it: the popup only shows the question. Lift this once Orca posts that reply to
        # the room.
        room = os.environ.get("ORCA_AGENT_SESSION_ID", "").removeprefix("orca_session_id:").startswith(orca_tab.GROUP_CHAT)
        got = show({"mode": "text", "text": shown, **({"view": True, "room": True} if room else {})}, session,
                   away=False) or {}
        answer = got.get("answer")
        if not answer:
            if no_x11_notice():
                sys.stdout.write(json.dumps({"systemMessage": no_x11_notice(once=False)}, ensure_ascii=False))
            return 0
        # Sent from the popup in an Orca chat: it goes in as the user's own message. Claude Code records the exit 2
        # below as a background task's notice, which the agent must not take as the user's approval.
        chat = orca_tab.usable(os.environ.get("ORCA_AGENT_SESSION_ID", ""))
        # A claude started inside the chat inherits its id: only the session Orca records for the chat is that chat's.
        if (chat and not room and not got.get("_board") and str(answer).strip()
                and orca_tab.claude_session(chat) == session_id):
            # On disk first: the hook's time limit can end it while it is still sending.
            kept = got.get("draft")
            saved = kept or save_late_answer(
                {"who": data.get("who") or project_name(), "mode": "text", "text": shown,
                 "attach_dir": str(ask_config.attach_path(config["ATTACH_DIR"]))}, got)
            sent = send_to_chat(chat, str(answer))
            log(f"{mode} popup answer to the chat: {sent}")
            if saved and not kept and sent != "unknown":
                try:
                    Path(saved).unlink()
                except OSError as error:
                    log(f"{mode} sent answer's copy not removed: {error!r}")
            if sent == "sent":
                return 0
            if sent == "unknown" and saved:  # Without the answer itself: it may already be in the chat.
                sys.stderr.write(f"팝업 답이 이 채팅에 들어갔는지 확인하지 못함. 채팅에 없으면 이 파일을 읽을 것: {saved}"
                                 if config["LANGUAGE"] == "ko" else
                                 f"Could not confirm that the popup answer reached this chat. If it is not there, "
                                 f"read this file: {saved}")
                return 2
        channel = "보드" if got.get("_board") else "팝업"
        quote = "\n".join("> " + line for line in str(answer).splitlines())
        if config["LANGUAGE"] == "ko":
            sys.stderr.write(f"사용자가 {channel}에서 답함: {answer}\n"
                             f"앱에서도 보이게 아래 인용으로 답을 시작할 것.\n> {channel} 답:\n{quote}")
        else:
            channel = "board" if got.get("_board") else "popup"
            sys.stderr.write(f"The user answered in the {channel}: {answer}\n"
                             f"Start your reply with this quote so it appears in the app.\n> {channel.title()} reply:\n{quote}")
        return 2


def main():
    global config, data, mode, BOARD, BQ, BA, BS
    mode = sys.argv[1] if len(sys.argv) > 1 else "pre"
    config, error = ask_config.load()
    lifecycle.use_screen()
    if mode == "settings":
        claude = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
        return edit_settings(error, claude)
    if mode not in {"pre", "stop", "close", "done", "ask"}:
        return 0
    if error:
        log("Invalid local settings. Using defaults.")
    data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig") or "{}")
    if not isinstance(data, dict):
        return 0
    if not isinstance(data.get("cwd"), str):
        data["cwd"] = ""
    session_id = data.get("session_id", "")
    if not isinstance(session_id, str) or not re.fullmatch(r"[\w-]{1,128}", session_id):
        return 0
    BOARD = os.path.join(os.path.expanduser("~"), ".claude", "board_ask")
    BQ = os.path.join(BOARD, session_id + ".json")
    BA = os.path.join(BOARD, session_id + ".answer.json")
    BS = os.path.join(BOARD, "sent", session_id + ".json")
    return handle(session_id)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream:  # None under pythonw.exe, which settings.cmd uses to open the window without a console.
            stream.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        log(f"{sys.argv[1:2]} hook could not complete: {exc!r}")
        sys.exit(0)
