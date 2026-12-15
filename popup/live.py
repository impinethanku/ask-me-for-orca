"""Open popups and the history of popups, one JSON file each, read by the Orca plugin.

  live/<sid>.json     a popup that is open now (who, first line)
  live/<sid>.min      exists while the popup is folded into its icon; holds the icon's slot
  live/<sid>.open     written by the plugin to unfold the popup; the popup window deletes it
  history/<time>.json a popup that opened, with the chat it came from; the newest KEEP stay

While a popup is open its hook touches <sid>.json every few seconds: a process id alone could be reused.
"""

import json
import os
import re
import time
import ctypes
import hashlib
from contextlib import contextmanager
import stat

if os.name == "nt":
    from ctypes import wintypes

import ask_config

TEXT_MAX = 200
PREVIEW = "preview"
KEEP = 20
_POSIX_LOCK_ROOT = "/tmp"  # Shared across hook and worker environments.


def path(sid, ext):
    return ask_config.LIVE / f"{sid}.{ext}"


def posix_lock_dir():
    """A private directory for locks shared by the hook and its worker."""
    directory = os.path.join(_POSIX_LOCK_ROOT, "ask-popup-orca-" + str(os.getuid()))
    try:
        os.mkdir(directory, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(directory)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("Unsafe popup lock directory")
    return directory


def posix_lock_file(identity):
    """Open a private, stable lock file without following a link."""
    filename = hashlib.sha256(identity.encode("utf-8")).hexdigest() + ".lock"
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(os.path.join(posix_lock_dir(), filename), flags, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd)
        raise PermissionError("Unsafe popup lock file")
    return fd


@contextmanager
def locked(sid):
    """Share the session's file cleanup lock with the worker, even across process exits."""
    if os.name != "nt":
        import fcntl
        identity = "live\0" + str(ask_config.LIVE.resolve()) + "\0" + sid
        fd = posix_lock_file(identity)
        try:
            end = time.monotonic() + 15
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= end:
                        raise OSError("Timed out locking popup files")
                    time.sleep(0.05)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
        return
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    api.CreateMutexW.restype = wintypes.HANDLE
    api.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    api.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    api.CloseHandle.argtypes = (wintypes.HANDLE,)
    key = (os.path.normcase(str(ask_config.LIVE.resolve())) + "\0" + sid).encode()
    handle = api.CreateMutexW(None, False, "Local\\AskPopupLive_" + hashlib.sha256(key).hexdigest())
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if api.WaitForSingleObject(handle, 15000) not in (0, 0x80):
            raise OSError("Timed out locking popup files")
        try:
            yield
        finally:
            api.ReleaseMutex(handle)
    finally:
        api.CloseHandle(handle)


def first_line(spec):
    if spec.get("mode") == "questions":
        text = (spec["questions"][0].get("question") or "").strip()
    else:
        import ask_popup_question
        text = ask_popup_question.asked_line(spec.get("text") or "")
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`]+", "", " ".join(text.split()))
    return text if len(text) <= TEXT_MAX else text[:TEXT_MAX - 1] + "…"


def put(sid, spec, who):
    try:
        with locked(sid):
            write(path(sid, "json"), {"id": sid, "who": who, "text": first_line(spec), "created": time.time(),
                                      "preview": sid == PREVIEW, "pid": os.getpid()})
    except OSError:
        pass


def remember(spec, who, chat, cwd, terminal=""):
    """Add a popup to the history. Returns its file, or None when it couldn't be written."""
    folder = ask_config.HISTORY
    entry = folder / f"{time.time_ns()}.json"
    try:
        write(entry, {"who": who, "text": first_line(spec), "created": time.time(), "chat": chat, "cwd": cwd, "terminal": terminal, "draft": ""})
        for old in sorted(folder.glob("*.json"))[:-KEEP]:
            old.unlink(missing_ok=True)
    except OSError:
        return None
    return entry


def keep_draft(entry, draft):
    """The time ran out with an unsent answer: say where it was saved."""
    try:
        write(entry, json.loads(entry.read_text(encoding="utf-8")) | {"draft": draft})
    except (OSError, ValueError):
        pass


def write(target, entry):
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, target)


def touch(sid):
    try:
        os.utime(path(sid, "json"))
    except OSError:
        pass


def protected(sid):
    if path(sid, "hold").exists():
        return True
    if path(sid, "typing").exists():
        try:
            path(sid, "hold").touch()
        except OSError:
            pass
        return True
    return False


def clear_typing(sid):
    for ext in ("typing", "hold"):
        try:
            path(sid, ext).unlink(missing_ok=True)
        except OSError:
            pass


def fold_clear(sid):
    for ext in ("min", "open"):
        try:
            path(sid, ext).unlink(missing_ok=True)
        except OSError:
            pass


def remove(sid):
    for ext in ("json", "place"):
        try:
            path(sid, ext).unlink(missing_ok=True)
        except OSError:
            pass
    fold_clear(sid)
    clear_typing(sid)
