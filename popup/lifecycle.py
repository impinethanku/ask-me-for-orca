"""Is the Orca plugin that installed these hooks turned off? Orca itself being closed does not count.

The plugin's worker rewrites `alive` every few seconds (Orca's process id and program path) and removes
`disabled`. When the worker stops it starts watch() in a separate process, because a worker can't tell
quitting Orca from disabling, removing or updating the plugin:
  - a new worker writes `alive` again (update, restart) -> nothing to do
  - the Orca process goes away (Orca quit)             -> nothing to do, popups keep working
  - neither                                            -> ask Orca (`orca plugin list`): disabled or
    removed -> write `disabled`; still on -> nothing. If Orca can't be asked, the silence counts as off.
While `disabled` exists the question hooks do nothing, whether Orca runs or not.
"""

import ctypes
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time

import ask_config

ALIVE = ask_config.HERE / "alive"
DISABLED = ask_config.HERE / "disabled"
GRACE_SEC = 20  # Long enough for Orca to finish quitting, or to start the next worker.
STALE_SEC = 60  # For a worker that never got to start watch().
ON = {"running", "restarting", "idle", "errored"}  # Plugin states in which it is still turned on.


def program_of(pid):
    """Full path of a running process, "" when there is none."""
    if sys.platform == "linux":
        try:
            return os.readlink("/proc/{}/exe".format(int(pid))) if int(pid) > 0 else ""
        except (OSError, TypeError, ValueError):
            return ""
    if sys.platform == "darwin":
        try:
            pid = int(pid)
            if pid <= 0:
                return ""
            result = subprocess.run(["ps", "-p", str(pid), "-o", "comm="],
                                    capture_output=True, text=True, timeout=3)
            name = result.stdout.strip() if result.returncode == 0 else ""
            if os.path.isabs(name) and os.path.isfile(name):
                return os.path.realpath(name)
            result = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                                    capture_output=True, text=True, timeout=3)
            argv = shlex.split(result.stdout) if result.returncode == 0 else []
            name = argv[0] if argv else name
            path = name if os.path.isabs(name) else shutil.which(name)
            return os.path.realpath(path) if path and os.path.isfile(path) else ""
        except (OSError, ValueError, subprocess.SubprocessError):
            return ""
    try:
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        handle = k.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return ""
        try:
            handle = ctypes.c_void_p(handle)
            code = ctypes.c_ulong()
            if not k.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
                return ""
            buf = ctypes.create_unicode_buffer(1024)
            n = ctypes.c_ulong(len(buf))
            return buf.value if k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(n)) else ""
        finally:
            k.CloseHandle(handle)
    except (AttributeError, OSError, TypeError, ValueError):
        return ""


def read_alive():
    try:
        info = json.loads(ALIVE.read_text(encoding="utf-8"))
        return info if isinstance(info, dict) else {}
    except (OSError, ValueError):
        return {}


def app_bundle(exe):
    """/Applications/Orca.app for any program inside it; a path outside an app stays as it is."""
    return next((str(up) for up in reversed(Path(exe).parents) if up.suffix == ".app"), exe)


def orca_running(info):
    """The same Orca process as the worker's: the id alone could belong to another program by now."""
    path, exe = program_of(info.get("pid")) if info.get("pid") else "", str(info.get("exe"))
    if sys.platform == "darwin":  # The worker runs in a helper app inside Orca.app, so compare the outer app.
        # Resolve links first, or a link outside the app would never match the app it points into.
        path, exe = app_bundle(os.path.realpath(path) if path else ""), app_bundle(os.path.realpath(exe))
    try:
        return bool(path) and os.path.samefile(path, exe)  # Also through a link.
    except OSError:
        return False


def stamp():
    try:
        return ALIVE.stat().st_mtime_ns
    except OSError:
        return None


def mark_disabled():
    try:
        DISABLED.touch()
    except OSError:
        pass


def bundled_clis(exe):
    """Where Orca's own CLI can be, next to the app. The same places as cliPath() in the worker."""
    folder = Path(exe).parent
    if os.name == "nt":
        return [folder / "resources" / "bin" / "orca.cmd"]
    if sys.platform == "darwin":  # .../Orca.app/Contents/MacOS/Orca, or a helper app further in.
        return [up / "Resources" / "bin" / "orca" for up in Path(exe).parents if up.name == "Contents"]
    return [folder / "resources" / "bin" / "orca-ide"]


def orca_cli(info=None):
    """Orca's CLI: the app's own first, then the one on PATH. On Linux `orca` is the GNOME screen reader."""
    exe = (read_alive() if info is None else info).get("exe")
    bundled = next((str(cli) for cli in bundled_clis(str(exe)) if cli.is_file()), None) if exe else None
    return bundled or shutil.which("orca-ide" if sys.platform == "linux" else "orca") or ""


SCREEN = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DESKTOP_SESSION", "KDE_FULL_SESSION", "KDE_SESSION_VERSION",
          "XDG_RUNTIME_DIR", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "XDG_SESSION_DESKTOP", "XDG_DATA_DIRS",
          "XDG_CONFIG_DIRS", "DBUS_SESSION_BUS_ADDRESS")


def use_screen():
    """Linux: Orca starts plugin workers without DISPLAY, so no window could open from one.
    Other programs the same Orca started still have it; only the variables about the screen are taken."""
    if sys.platform != "linux" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return
    orca = read_alive().get("pid")
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            # The name may hold spaces and brackets, so read after the last ")": state, parent id.
            if int(folder.joinpath("stat").read_text().rpartition(")")[2].split()[1]) != orca:
                continue
            pairs = (line.partition("=") for line in os.fsdecode(folder.joinpath("environ").read_bytes()).split("\0"))
            found = {name: value for name, _, value in pairs if name in SCREEN and value}
        except (OSError, ValueError, IndexError):
            continue
        if found.get("DISPLAY") or found.get("WAYLAND_DISPLAY"):
            os.environ.update(found)
            return


def plugin_on(info):
    """What Orca itself says about the plugin: True, False, or None when it can't be asked.
    Needed because an enabled plugin can be without a worker: "Restart" leaves it idle until it is used."""
    command = orca_cli(info)
    if not command:
        return None
    env = dict(os.environ)
    if info.get("profile"):
        env["ORCA_USER_DATA_PATH"] = str(info["profile"])  # The Orca the worker belonged to.
    try:
        reply = subprocess.run([command, "plugin", "list", "--json"], capture_output=True, timeout=15, env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        plugins = json.loads(reply.stdout.decode("utf-8", "replace"))["result"]["plugins"]
        return any(str(p.get("pluginKey")).endswith(".ask-popup") and p.get("status") in ON for p in plugins)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return None


def may_answer(info):
    """Cheap look before the CLI (most of a second): is the app that wrote the profile's runtime file alive?"""
    try:
        pid = json.loads(Path(str(info["profile"]), "orca-runtime.json").read_text(encoding="utf-8"))["pid"]
    except (KeyError, OSError, ValueError, TypeError):
        return True  # Unsure: ask.
    return bool(program_of(pid))


def inactive():
    if DISABLED.exists():
        return True
    written = stamp()
    if written is None or time.time() - written / 1e9 <= STALE_SEC:
        return False
    info = read_alive()
    # Orca may have been closed and opened again since, with the plugin off: its own answer comes first.
    on = plugin_on(info) if may_answer(info) else None
    if on or (on is None and not orca_running(info)):
        return False
    if stamp() != written:
        return False  # A worker started while Orca was being asked.
    mark_disabled()  # Stays after Orca quits; a worker that starts again removes it.
    return True


def watch(grace=GRACE_SEC, step=1.0, ask_every=3.0):
    info, first = read_alive(), stamp()
    start = asked = time.monotonic()
    off = 0
    while time.monotonic() - start < grace and off < 2:  # Twice in a row: an update can hide it for a moment.
        time.sleep(step)
        if stamp() != first or not orca_running(info):
            return False
        if time.monotonic() - asked >= ask_every:
            off = off + 1 if plugin_on(info) is False else 0
            asked = time.monotonic()
    if off < 2 and plugin_on(info):
        return False
    if stamp() != first or not orca_running(info):
        return False  # A worker started, or Orca quit, while it was being asked.
    mark_disabled()
    return True


if __name__ == "__main__":
    watch()
