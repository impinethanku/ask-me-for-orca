"""One live popup per Windows user session and Claude session ID."""

import ctypes
import hashlib
import os
import tempfile
from contextlib import contextmanager
from uuid import uuid4

import live

if os.name == "nt":
    from ctypes import wintypes

CREATED_ALREADY = 183
EVENT_MODIFY_STATE = 2


def kernel():
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    api.CreateEventW.restype = wintypes.HANDLE
    api.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    api.OpenEventW.restype = wintypes.HANDLE
    api.SetEvent.argtypes = (wintypes.HANDLE,)
    api.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    api.WaitForSingleObject.restype = wintypes.DWORD
    api.CloseHandle.argtypes = (wintypes.HANDLE,)
    return api


class PopupSession:
    def __init__(self, session_id):
        self.session_id = session_id
        identity = os.path.normcase(tempfile.gettempdir()) + "\0" + session_id
        self.name = "Local\\ClaudeAskPopup_" + hashlib.sha256(identity.encode()).hexdigest()
        self.api = kernel()
        self.handle = None
        self.lifetime = self.name + "_" + uuid4().hex
        self.lifetime_handle = None

    def __enter__(self):
        handle = self.api.CreateEventW(None, True, False, self.name)
        error = ctypes.get_last_error()
        if not handle:
            raise ctypes.WinError(error)
        if error == CREATED_ALREADY:
            self.api.CloseHandle(handle)
            return None
        self.handle = handle
        self.lifetime_handle = self.api.CreateEventW(None, True, False, self.lifetime)
        if not self.lifetime_handle:
            error = ctypes.get_last_error()
            self.__exit__()
            raise ctypes.WinError(error)
        live.clear_typing(self.session_id)  # A crashed popup may have left its marker behind.
        return self

    def __exit__(self, *_):
        if self.lifetime_handle:
            self.api.CloseHandle(self.lifetime_handle)
            self.lifetime_handle = None
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None

    def cancelled(self):
        return self.api.WaitForSingleObject(self.handle, 0) == 0

    def alive(self):
        handle = self.api.OpenEventW(EVENT_MODIFY_STATE, False, self.name)
        if handle:
            self.api.CloseHandle(handle)
        return bool(handle)

    def cancel(self):
        handle = self.api.OpenEventW(EVENT_MODIFY_STATE, False, self.name)
        if not handle:
            return False
        try:
            return bool(self.api.SetEvent(handle))
        finally:
            self.api.CloseHandle(handle)


class _PosixPopupSession:
    """An exclusive file lock with a token-scoped cancellation marker."""

    def __init__(self, session_id):
        self.session_id = session_id
        identity = "session\0" + session_id
        self.name = "Local\\ClaudeAskPopup_" + hashlib.sha256(identity.encode()).hexdigest()
        self.fd = None
        self.token = uuid4().hex

    def _open(self):
        return live.posix_lock_file("session\0" + self.session_id)

    def _cancel_path(self):
        return os.path.join(live.posix_lock_dir(), self.name.rsplit("_", 1)[-1] + ".cancel")

    @contextmanager
    def _state_lock(self):
        import fcntl
        fd = live.posix_lock_file("state\0" + self.session_id)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def __enter__(self):
        import fcntl
        fd = self._open()
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                return None
            with self._state_lock():
                try:
                    os.unlink(self._cancel_path())
                except FileNotFoundError:
                    pass
                os.ftruncate(fd, 0)
                os.write(fd, self.token.encode("ascii"))
                os.fsync(fd)
            self.fd = fd
            live.clear_typing(self.session_id)
            return self
        except BaseException:
            if self.fd is None:
                os.close(fd)
            else:
                self.__exit__()
            raise

    def __exit__(self, *_):
        if self.fd is not None:
            try:
                with self._state_lock():
                    try:
                        os.unlink(self._cancel_path())
                    except FileNotFoundError:
                        pass
            finally:
                os.close(self.fd)
                self.fd = None

    def cancelled(self):
        try:
            with open(self._cancel_path(), "r", encoding="ascii") as marker:
                return marker.read() == self.token
        except OSError:
            return False

    def alive(self):
        import fcntl
        fd = self._open()
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return False
            except BlockingIOError:
                return True
        finally:
            os.close(fd)

    def cancel(self):
        import fcntl
        with self._state_lock():
            fd = self._open()
            try:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return False
                except BlockingIOError:
                    pass
                os.lseek(fd, 0, os.SEEK_SET)
                token = os.read(fd, 128).decode("ascii")
                if not token:
                    return False
                marker = self._cancel_path()
                temp = marker + "." + uuid4().hex
                try:
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                    with os.fdopen(os.open(temp, flags, 0o600), "w", encoding="ascii") as stream:
                        stream.write(token)
                    os.replace(temp, marker)
                finally:
                    try:
                        os.unlink(temp)
                    except FileNotFoundError:
                        pass
                return True
            finally:
                os.close(fd)


if os.name != "nt":
    PopupSession = _PosixPopupSession
