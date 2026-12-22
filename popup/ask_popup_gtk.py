"""GTK3 and WebKit2 Ask Me popup. Usage: ask_popup_gtk.py spec.json out.json."""

import base64
from contextlib import contextmanager
import ctypes
import ctypes.util
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
import uuid
from urllib.parse import unquote, urlparse


EXIT_UNAVAILABLE = 3
NEEDS_XWAYLAND = "needs XWayland: Ask Me shows its window through X11 on Linux"
# Only the top page gets the bridge and its key. A visual's iframe (sandbox without allow-same-origin) can still call
# webkit.messageHandlers.askMe itself, but it can't read the top page's script, so its messages lack the key and do nothing.
BRIDGE = """(function (key) {
  var listeners = [];
  window.chrome = window.chrome || {};
  window.chrome.webview = {
    postMessage: function (message) {
      window.webkit.messageHandlers.askMe.postMessage(key + String(message));
    },
    addEventListener: function (name, listener) {
      if (name === 'message') listeners.push(listener);
    }
  };
  window.__askMeReceive = function (message) {
    listeners.forEach(function (listener) { listener({data: message}); });
  };
})(KEY);"""
IMAGE = re.compile(r"^data:image/(png|jpeg|jpg|gif|bmp|webp);base64,(.+)$", re.S)


def unavailable(reason):
    print("Ask Me GTK unavailable: " + str(reason).replace("\n", " "), file=sys.stderr)
    return EXIT_UNAVAILABLE


def load_gtk():
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        raise RuntimeError("DISPLAY and WAYLAND_DISPLAY are missing")
    if not os.environ.get("DISPLAY"):
        # WebKit draws an empty window under a bare Wayland session (seen on WSLg), so X11 is required.
        raise RuntimeError(NEEDS_XWAYLAND)
    os.environ["GDK_BACKEND"] = "x11"
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        try:
            gi.require_version("WebKit2", "4.1")
            webkit_version = "4.1"
        except ValueError:
            gi.require_version("WebKit2", "4.0")
            webkit_version = "4.0"
        from gi.repository import Gdk, GLib, Gtk, WebKit2
    except (ImportError, ValueError) as exc:
        raise RuntimeError("GTK3 or WebKit2 4.1/4.0 missing: " + str(exc)) from exc
    try:
        initialized = Gtk.init_check(None)
        if isinstance(initialized, tuple):
            initialized = initialized[0]
        if not initialized or Gdk.Display.get_default() is None:
            raise RuntimeError("GTK cannot open the display (X11/Wayland)")
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError("GTK display initialization failed: " + str(exc)) from exc
    return Gdk, GLib, Gtk, WebKit2, webkit_version


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def save_images(images, folder):
    if not images:
        return []
    created = []
    try:
        dest = Path(folder)
        dest.mkdir(parents=True, exist_ok=True)
        for data in images:
            match = IMAGE.fullmatch(str(data))
            if not match:
                raise ValueError("unsupported image format")
            ext = "jpg" if match.group(1) == "jpeg" else match.group(1)
            raw = base64.b64decode(match.group(2), validate=True)
            stamp = time.strftime("%Y%m%d_%H%M%S") + "_%03d" % (time.time_ns() // 1000000 % 1000)
            path = dest / (stamp + "." + ext)
            number = 1
            while path.exists():
                path = dest / (stamp + "_" + str(number) + "." + ext)
                number += 1
            path.write_bytes(raw)
            created.append(str(path))
    except Exception:
        for path in created:
            try:
                Path(path).unlink()
            except OSError:
                pass
        raise
    return created


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (OSError, TypeError, ValueError):
        return False


def raise_app(name):
    """Activate an X11 application by its window class or instance name."""
    name = str(name or "").strip()
    if not name:
        return "off"
    name = re.sub(r"(?i)\.exe$", "", name)
    if name.casefold() == "orca":
        name = "orca-ide"  # Its window's name on Linux.
    pattern = "^" + "".join("[" + c.lower() + c.upper() + "]" if c.isascii() and c.isalpha()
                           else re.escape(c) for c in name) + "$"
    try:
        for visible in (True, False):
            for window_class in ("--class", "--classname"):
                args = ["xdotool", "search"]
                if visible:
                    args.append("--onlyvisible")
                found = subprocess.run(args + [window_class, pattern],
                                       capture_output=True, text=True, timeout=3)
                if found.returncode:
                    continue
                for window in found.stdout.splitlines():
                    if not visible:
                        subprocess.run(["xdotool", "windowmap", window],
                                       capture_output=True, timeout=3)
                    active = subprocess.run(["xdotool", "windowactivate", window],
                                            capture_output=True, timeout=3)
                    raised = subprocess.run(["xdotool", "windowraise", window],
                                            capture_output=True, timeout=3)
                    if active.returncode == 0 and raised.returncode == 0:
                        return "ok"
        return "no-window"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return str(exc)


class XScreenSaverInfo(ctypes.Structure):
    _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int),
                ("kind", ctypes.c_int), ("since", ctypes.c_ulong),
                ("idle", ctypes.c_ulong), ("event_mask", ctypes.c_ulong)]


class X11Idle:
    def __init__(self):
        try:
            self.x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
            self.xss = ctypes.CDLL(ctypes.util.find_library("Xss") or "libXss.so.1")
        except OSError as exc:
            raise RuntimeError("X11 idle library missing: " + str(exc)) from exc
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.x11.XDefaultRootWindow.restype = ctypes.c_ulong
        self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.xss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                                   ctypes.POINTER(XScreenSaverInfo)]
        self.xss.XScreenSaverQueryInfo.restype = ctypes.c_int
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            raise RuntimeError("X11 idle display unavailable")
        self.root = self.x11.XDefaultRootWindow(self.display)
        try:
            self.seconds()
        except RuntimeError:
            self.close()
            raise

    def seconds(self):
        info = XScreenSaverInfo()
        if not self.xss.XScreenSaverQueryInfo(self.display, self.root, ctypes.byref(info)):
            raise RuntimeError("XScreenSaver idle extension unavailable")
        return info.idle / 1000.0

    def close(self):
        if self.display:
            self.x11.XCloseDisplay(self.display)
            self.display = None


def popup_top(height, top, bottom, gap, taken):
    cursor = bottom
    for slot in sorted(taken, key=lambda item: item["Top"], reverse=True):
        low = max(top, slot["Top"])
        high = min(bottom, slot["Bottom"])
        if high <= top or low >= bottom:
            continue
        if cursor - height >= high + gap:
            return cursor - height
        cursor = min(cursor, low - gap)
    return cursor - height if cursor - height >= top else None


@contextmanager
def place_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / ".ask_popup_place.lock").open("a+b") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def reserve_place(path, height, top, bottom, gap, columns=1, resize=False,
                  folded=False, force_bottom=False, test=False):
    """Reserve one shared vertical slot under a process lock."""
    path = Path(path)
    with place_lock(path):
        taken, own = [], None
        for entry in path.parent.glob("*.place"):
            try:
                slot = json.loads(entry.read_text(encoding="utf-8"))
                if entry == path:
                    own = slot
                    continue
                if not pid_alive(slot.get("Pid")):
                    continue
                if not slot.get("Test"):
                    heartbeat = entry.with_suffix(".json")
                    if not heartbeat.exists() or time.time() - heartbeat.stat().st_mtime > 30:
                        continue
                taken.append({key: int(slot[key]) for key in ("Top", "Bottom", "Column")})
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
        column = 0
        if resize and own and int(own.get("Pid") or -1) == os.getpid():
            column = int(own.get("Column") or 0)
            floor = top
            for slot in taken:
                if slot["Column"] == column and slot["Bottom"] <= int(own["Top"]):
                    floor = max(floor, slot["Bottom"] + gap)
            edge = int(own["Bottom"])
            position = max(floor, edge - height)
        elif force_bottom:
            edge = bottom
            position = bottom - height
        else:
            position = None
            for col in range(max(1, columns)):
                column = col
                position = popup_top(height, top, bottom, gap,
                                     [s for s in taken if s["Column"] == col])
                if position is not None:
                    break
            if position is None:
                return None
            edge = position + height
        slot = {"Top": int(position), "Bottom": int(edge),
                "Height": int(edge - position), "Pid": os.getpid(),
                "Test": bool(test), "Folded": bool(folded), "Column": column}
        try:
            write_json(path, slot)
        except OSError:
            pass
        return slot


def clear_place(path):
    if not path:
        return
    path = Path(path)
    try:
        with place_lock(path):
            if path.is_file() and int(json.loads(path.read_text(encoding="utf-8")).get("Pid") or -1) == os.getpid():
                path.unlink()
    except (OSError, ValueError, TypeError):
        pass


class Popup:
    def __init__(self, spec, out, modules):
        self.spec, self.out = spec, Path(out)
        self.Gdk, self.GLib, self.Gtk, self.WebKit2, _ = modules
        self.result = None
        self.reason = ""
        self.failed = False
        self.ready = False
        self.draft = {}
        self.draft_images = []
        self.key = secrets.token_hex(16)  # Sent with each page message; see BRIDGE.
        self.stray = False
        self.restore_images = None
        self.closed = False
        self.folded = False
        self.away_sec = float(spec.get("away_sec") or 0)
        self.idle = None
        if self.away_sec > 0:
            try:
                self.idle = X11Idle()
            except RuntimeError as exc:
                # XWayland has no XScreenSaver extension; the popup still opens, it just never closes for being away.
                print("Ask Me GTK: away check off: " + str(exc), file=sys.stderr)
                self.away_sec = 0
                self.clear_away_note = True  # The page loads later; page_shown() clears it.
        test = spec.get("_test") or {}
        self.scale = max(1, float(test.get("scale") or 1))
        self.width = int((640 if spec.get("mode") == "settings" else 600) * self.scale)
        self.height = int(360 * self.scale)
        self.place_path = test.get("place") or spec.get("place")
        self.placed = False
        self.spot = None
        self.moved = False
        self.open_position = None
        self.attach_dir = spec.get("attach_dir") or tempfile.gettempdir()
        self.window = self.Gtk.Window(type=self.Gtk.WindowType.TOPLEVEL)
        self.window.set_title(spec.get("title") or "Ask Me")
        self.window.set_decorated(False)
        self.window.set_keep_above(True)
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        self.window.set_focus_on_map(False)
        self.window.set_accept_focus(False)
        self.window.set_default_size(self.width, self.height)
        self.window.connect("delete-event", self.on_delete)
        self.window.connect("destroy", self.on_destroy)
        self.window.connect("button-press-event", self.on_click)

        self.manager = self.WebKit2.UserContentManager()
        self.manager.register_script_message_handler("askMe")
        self.manager.connect("script-message-received::askMe", self.on_message)
        script = self.WebKit2.UserScript.new(
            BRIDGE.replace("KEY", json.dumps(self.key)), self.WebKit2.UserContentInjectedFrames.TOP_FRAME,
            self.WebKit2.UserScriptInjectionTime.START, None, None)
        self.manager.add_script(script)
        # GTK's scrollbar lies over the page, so the room the page leaves for one would be missing from the margin.
        self.manager.add_style_sheet(self.WebKit2.UserStyleSheet.new(
            "main{padding-right:16px!important}", self.WebKit2.UserContentInjectedFrames.TOP_FRAME,
            self.WebKit2.UserStyleLevel.USER, None, None))
        self.web = self.WebKit2.WebView.new_with_user_content_manager(self.manager)
        if self.scale != 1:
            self.web.set_zoom_level(self.scale)
        self.web.set_background_color(self.Gdk.RGBA(0.11, 0.11, 0.12, 1.0))
        settings = self.web.get_settings()
        settings.set_enable_developer_extras(False)
        settings.set_javascript_can_open_windows_automatically(False)
        self.web.connect("web-process-terminated", self.on_process_failed)
        self.web.connect("load-failed", self.on_load_failed)
        self.web.connect("load-changed", self.on_load_changed)
        self.web.connect("decide-policy", self.on_policy)
        self.web.connect("key-press-event", self.on_key_press)
        self.window.add(self.web)

        self.window.show_all()
        self.place(self.height)
        self.web.load_html(str(spec["page"]), "file:///")
        self.GLib.timeout_add(8000, self.check_ready)
        self.GLib.timeout_add(2000, self.check_owner)
        self.GLib.timeout_add(100, self.check_board)
        self.GLib.timeout_add(300, self.check_unfold)
        wait = max(1, int(float(spec.get("wait_sec") or 300)))
        self.GLib.timeout_add_seconds(wait, self.on_timeout)

    def bounds(self):
        screen = self.Gdk.Screen.get_default()
        monitor = screen.get_primary_monitor()
        if monitor < 0:
            monitor = 0
        rect = screen.get_monitor_workarea(monitor)
        return rect.x, rect.y, rect.width, rect.height

    def place(self, height):
        x, y, w, h = self.bounds()
        inset, gap = int(16 * self.scale), int(8 * self.scale)
        workh = (self.spec.get("_test") or {}).get("workh")
        max_h = int(float(workh) * .85) if workh else int(h * .85)
        self.height = min(max(int(160 * self.scale), int(height)),
                          max(int(160 * self.scale), max_h))
        top, bottom = y + inset, y + h - inset
        if workh:
            top, bottom = 0, int(workh)
        slot = None
        if self.place_path and self.spec.get("mode") != "settings":
            columns = max(1, (w - inset * 2 + gap) // (self.width + gap))
            slot = reserve_place(self.place_path, self.height, top, bottom, gap,
                                 columns=columns, resize=self.placed,
                                 test=bool(self.spec.get("_test")))
            if slot is None:
                if self.spec.get("fold"):
                    self.window.resize(self.width, self.height)
                    self.set_fold(True)
                    return
                slot = reserve_place(self.place_path, self.height, top, bottom, gap,
                                     force_bottom=True, test=bool(self.spec.get("_test")))
            self.height = slot["Height"]
        slot_top = slot["Top"] if slot else bottom - self.height
        column = slot["Column"] if slot else 0
        self.window.resize(self.width, self.height)
        if not self.placed and self.spec.get("mode") == "settings":
            pos = (x + (w - self.width) // 2, y + (h - self.height) // 2)
        elif self.moved or (self.placed and self.spot is not None and
                            self.window.get_position() != self.spot):
            self.moved = True
            pos = self.window.get_position()
        else:
            pos = (x + w - self.width - inset - column * (self.width + gap), slot_top)
        self.window.move(*pos)
        self.spot = pos
        self.placed = True

    def emit(self, data):
        encoded = json.dumps(json.dumps(data, ensure_ascii=False))
        self.web.run_javascript("window.__askMeReceive(" + encoded + ");", None, None, None)

    def on_click(self, *_):
        self.focus()
        return False

    def on_key_press(self, web, event):
        if not (event.state & self.Gdk.ModifierType.CONTROL_MASK):
            return False
        if event.keyval not in (self.Gdk.KEY_v, self.Gdk.KEY_V):
            return False
        clipboard = self.Gtk.Clipboard.get(self.Gdk.SELECTION_CLIPBOARD)
        for mimetype in ("image/png", "image/jpeg", "image/gif", "image/bmp", "image/webp"):
            target = self.Gdk.Atom.intern(mimetype, False)
            content = clipboard.wait_for_contents(target)
            if content is None:
                continue
            data = content.get_data()
            if not data:
                continue
            encoded = "data:" + mimetype + ";base64," + base64.b64encode(bytes(data)).decode("ascii")
            self.web.run_javascript("addImage(" + json.dumps(encoded) + ");", None, None, None)
            return True
        return False

    def focus(self):
        if not self.window.get_accept_focus():
            self.window.set_accept_focus(True)
        self.window.present_with_time(self.Gdk.CURRENT_TIME)
        self.web.grab_focus()

    def on_policy(self, web, decision, kind):
        if kind == self.WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION:
            decision.ignore()
            return True
        if kind == self.WebKit2.PolicyDecisionType.NAVIGATION_ACTION and self.ready:
            decision.ignore()
            return True
        return False

    def on_load_failed(self, web, event, uri, error):
        self.abort("WebKit page load failed: " + str(error))
        return True

    def on_load_changed(self, web, event):
        if event == self.WebKit2.LoadEvent.FINISHED:
            self.page_shown()

    def page_shown(self):
        """The page loaded or sent its first size, whichever comes first (a folded popup sends no size)."""
        state = self.spec.get("screen_state")
        if state and not getattr(self, "screen_noted", False):
            # GTK opened a window on this display, so popups can show here. Tried again on the next signal if it fails.
            try:
                path = Path(state)
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")  # Unique even for two writes in one process.
                try:
                    tmp.write_text("ok", encoding="utf-8")
                    os.replace(tmp, path)
                finally:
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:
                        pass
                self.screen_noted = True
            except OSError:
                pass  # Tried again on the next load or size signal.
        if getattr(self, "clear_away_note", False):
            self.clear_away_note = False
            self.drop_away_note()
        self.ready = True

    def on_process_failed(self, web, reason):
        self.abort("WebKit web process terminated: " + str(reason))

    def crash_for_test(self):
        self.web.terminate_web_process()
        return False

    def check_ready(self):
        if not self.ready and self.result is None:
            self.abort("WebKit page did not load within 8 seconds")
        return False

    def check_owner(self):
        if self.closed:
            return False
        owner = self.spec.get("owner_pid")
        if owner is not None and not pid_alive(owner):
            self.reason = "hook-exited"
            self.window.destroy()
            return False
        if self.idle and not self.draft.get("has"):
            try:
                if self.idle.seconds() > self.away_sec:
                    self.reason, self.result = "away", {"away": True}
                    self.window.destroy()
                    return False
            except Exception as exc:
                # Losing the idle check later only turns off closing for being away; the question stays open.
                print("Ask Me GTK: away check off: " + str(exc), file=sys.stderr)
                idle, self.idle, self.away_sec = self.idle, None, 0
                try:
                    idle.close()
                except Exception:
                    pass
                # Before the page has loaded its script can't run yet; page_shown() clears the note then.
                if self.ready:
                    self.drop_away_note()
                else:
                    self.clear_away_note = True
        return True

    def check_board(self):
        if self.closed:
            return False
        path = self.spec.get("board_draft")
        if path and Path(path).exists():
            self.reason = "board"
            self.result = {"draft": self.save_draft()}
            self.window.destroy()
            return False
        return True

    def check_unfold(self):
        if self.closed:
            return False
        path = self.spec.get("unfold")
        if path and Path(path).exists():
            try:
                Path(path).unlink()
            except OSError:
                pass
            self.set_fold(False)
            self.focus()
        return True

    def on_timeout(self):
        if self.closed:
            return False
        self.reason = "timeout"
        self.window.destroy()
        return False

    def abort(self, why):
        if self.closed:
            return
        self.failed = True
        self.reason = why
        print("Ask Me GTK unavailable: " + why.replace("\n", " "), file=sys.stderr)
        self.window.destroy()

    def on_delete(self, *_):
        self.window.destroy()
        return True

    def on_destroy(self, *_):
        if self.closed:
            return
        self.closed = True
        if self.idle:
            try:
                self.idle.close()
            except Exception:
                pass  # Closing the away check must not stop the rest of the cleanup.
        try:
            self.finish()
        finally:
            self.Gtk.main_quit()  # Whatever failed above, the window process must still end.

    def finish(self):
        clear_place(self.place_path)
        if self.spec.get("fold"):
            try:
                Path(self.spec["fold"]).unlink(missing_ok=True)
            except OSError:
                pass
        if self.result is None:
            if self.failed:
                self.save_restore()
                self.save_draft()
            elif self.reason == "timeout":
                self.result = {"timeout": True, "draft": self.save_draft()}
            elif self.reason == "hook-exited":
                self.result = {"draft": self.save_draft()}
            elif not self.reason:
                self.result = {"closed": True}
        if self.result is not None:
            try:
                write_json(self.out, self.result)
            except OSError as exc:
                print("Ask Me GTK result write failed: " + str(exc), file=sys.stderr)
                self.failed = True

    def save_draft(self):
        if not self.draft.get("has"):
            return ""
        asked = ("\n".join(str(q.get("question") or "") for q in self.spec.get("questions", []))
                 if self.spec.get("mode") == "questions" else str(self.spec.get("text") or ""))
        for directory in (self.spec.get("draft_dir"), tempfile.gettempdir()):
            if not directory:
                continue
            try:
                dest = Path(directory)
                dest.mkdir(parents=True, exist_ok=True)
                imgs = (self.restore_images if self.restore_images is not None
                        else save_images(self.draft_images, dest))
                stamp = time.strftime("%Y%m%d_%H%M%S") + "_%03d" % (time.time_ns() // 1000000 % 1000)
                path = dest / ("draft_" + stamp + ".txt")
                body = str(self.spec.get("who") or "") + "\n\n" + asked + "\n\n---\n" + str(self.draft.get("text") or "") + "\n"
                if imgs:
                    body += "\n" + str(self.spec.get("labels", {}).get("attachment", "[Attached images]")) + " " + ", ".join(imgs) + "\n"
                path.write_text(body, encoding="utf-8-sig")
                return str(path)
            except (OSError, ValueError) as exc:
                print("Ask Me GTK draft save failed: " + str(exc), file=sys.stderr)
        return ""

    def save_restore(self):
        path = self.spec.get("restore")
        if not path or not self.draft.get("has"):
            return
        try:
            self.restore_images = save_images(self.draft_images, self.attach_dir)
            write_json(path, {"text": str(self.draft.get("text") or ""),
                              "fields": self.draft.get("fields") or [], "images": self.restore_images})
        except (OSError, ValueError) as exc:
            print("Ask Me GTK restore failed: " + str(exc), file=sys.stderr)

    def send(self, message):
        files = []
        try:
            files = save_images(message.get("images") or [], self.attach_dir)
            attached = (str(self.spec.get("labels", {}).get("attachment", "[Attached images]")) + " " + ", ".join(files)) if files else ""
            if message.get("answers"):
                answers = {key: str(val) for key, val in message["answers"].items()}
                if attached:
                    first = next(iter(answers))
                    answers[first] += " (" + attached + ")"
                result = {"answers": answers}
                if message.get("picked"):
                    result["picked"] = message["picked"]
            else:
                answer = str(message.get("answer") or "")
                if attached:
                    answer += ("\r\n\r\n" if answer else "") + attached
                result = {"answer": answer}
            write_json(self.out, result)
        except (OSError, ValueError) as exc:
            for path in files:
                try:
                    Path(path).unlink()
                except OSError:
                    pass
            self.emit({"type": "save_error", "why": str(exc)})
            return
        self.result = result
        self.reason = "send"
        self.window.destroy()

    def open_target(self, target):
        target = str(target or "").strip()
        if not target:
            return
        parsed = urlparse(target)
        if parsed.scheme in ("http", "https"):
            pass
        elif parsed.scheme == "file":
            target = unquote(parsed.path)
        if not target.startswith(("http://", "https://")):
            if not Path(target).is_absolute():
                return
            if not Path(target).exists():
                target = re.sub(r":\d+(?::\d+)?$", "", target)
                if not Path(target).exists():
                    return
        command = os.environ.get("ASK_POPUP_OPEN_COMMAND") or "xdg-open"
        try:
            subprocess.Popen([command, target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            print("Ask Me GTK open failed: " + str(exc), file=sys.stderr)

    def choose(self, field, is_folder):
        action = self.Gtk.FileChooserAction.SELECT_FOLDER if is_folder else self.Gtk.FileChooserAction.OPEN
        dialog = self.Gtk.FileChooserDialog(title="Choose", parent=self.window, action=action)
        dialog.add_button("Cancel", self.Gtk.ResponseType.CANCEL)
        dialog.add_button("Choose", self.Gtk.ResponseType.OK)
        if dialog.run() == self.Gtk.ResponseType.OK:
            self.emit({"type": "folder" if is_folder else "exe", "field": field, "path": dialog.get_filename()})
        dialog.destroy()

    def set_fold(self, on):
        if not self.spec.get("fold") or self.folded == on:
            return
        self.folded = on
        x, y, w, h = self.bounds()
        inset, gap = int(16 * self.scale), int(8 * self.scale)
        top, bottom = y + inset, y + h - inset
        workh = (self.spec.get("_test") or {}).get("workh")
        if workh:
            top, bottom = 0, int(workh)
        if on:
            self.open_position = self.window.get_position()
            self.moved = self.placed and self.spot is not None and self.open_position != self.spot
            side = int(52 * self.scale)
            # An icon takes a place in the same columns as the open windows, so the two can't overlap.
            columns = max(1, (w - inset * 2 + gap) // (self.width + gap))
            slot = reserve_place(self.place_path, side, top, bottom, gap,
                                 columns=columns, folded=True,
                                 test=bool(self.spec.get("_test"))) if self.place_path else None
            if slot is None and self.place_path:
                slot = reserve_place(self.place_path, side, top, bottom, gap,
                                     folded=True, force_bottom=True,
                                     test=bool(self.spec.get("_test")))
            slot_top = slot["Top"] if slot else bottom - side
            column = slot["Column"] if slot else 0
            index = max(0, (bottom - slot_top - side) // (side + gap))
            try:
                Path(self.spec["fold"]).write_text(str(index), encoding="utf-8")
            except OSError:
                pass
            self.window.resize(side, side)
            self.window.move(x + w - side - inset - column * (self.width + gap), slot_top)
        else:
            try:
                Path(self.spec["fold"]).unlink(missing_ok=True)
            except OSError:
                pass
            self.placed = False
            self.place(self.height)
            if self.moved and self.open_position is not None:
                self.window.move(*self.open_position)
                self.spot = self.open_position
        self.emit({"type": "folded", "on": on})

    def drag(self):
        display = self.Gdk.Display.get_default()
        seat = display.get_default_seat()
        pointer = seat.get_pointer()
        screen, px, py = pointer.get_position()
        self.window.begin_move_drag(1, int(px), int(py), self.Gdk.CURRENT_TIME)

    def drop_away_note(self):
        """The page says it closes after a while with no input; without the away check it doesn't."""
        try:
            self.web.run_javascript("SPEC.away_sec = 0; if (!SPEC.test) document.getElementById('note').textContent = '';",
                                    None, None, None)
        except Exception as exc:  # Only a stale line on the page; the popup keeps working.
            print("Ask Me GTK: away note: " + str(exc), file=sys.stderr)

    def on_message(self, manager, javascript_result):
        try:
            raw = javascript_result.get_js_value().to_string()
            if not secrets.compare_digest(raw[:len(self.key)].encode("utf-8"), self.key.encode("utf-8")):
                # From a frame without the key, such as a visual's iframe: nothing happens. Said once so a loop can't fill stderr.
                if not self.stray:
                    self.stray = True
                    print("Ask Me GTK: ignored a message from a frame other than the popup page", file=sys.stderr)
                return
            msg = json.loads(raw[len(self.key):])
            action = msg.get("type")
            if action == "size":
                self.page_shown()
                if not self.folded:
                    self.place(int(float(msg["h"]) * self.scale))
            elif action == "ready":
                test = self.spec.get("_test") or {}
                ready_file = test.get("ready_file")
                if ready_file:
                    Path(ready_file).write_text("ready", encoding="utf-8")
                if test.get("crash_after_ms"):
                    self.GLib.timeout_add(int(test["crash_after_ms"]), self.crash_for_test)
            elif action == "draft":
                self.draft = {"has": bool(msg.get("has")), "text": str(msg.get("text") or ""),
                              "fields": msg.get("fields") or []}
                if "images" in msg:
                    self.draft_images = msg["images"] or []
                draft_file = (self.spec.get("_test") or {}).get("draft_file")
                if draft_file:
                    Path(draft_file).write_text(self.draft["text"], encoding="utf-8")
                typing = self.spec.get("typing")
                if typing:
                    if self.draft["has"]:
                        Path(typing).write_text("1", encoding="utf-8")
                    else:
                        Path(typing).unlink(missing_ok=True)
            elif action == "send":
                self.send(msg)
            elif action == "skip":
                self.reason, self.result = "skip-button", {"skip": True}
                self.window.hide()
                status = raise_app(self.spec.get("focus_app"))
                if status not in ("ok", "off"):
                    print("Ask Me GTK raise app: " + status, file=sys.stderr)
                self.window.destroy()
            elif action == "close":
                self.reason, self.result = "close", {"closed": True}
                self.window.destroy()
            elif action == "focus":
                self.focus()
            elif action == "open":
                self.open_target(msg.get("target"))
            elif action == "browse":
                self.choose(msg.get("field"), True)
            elif action == "pickexe":
                self.choose(msg.get("field"), False)
            elif action == "fold":
                self.set_fold(True)
            elif action == "unfold":
                self.set_fold(False)
                self.focus()
            elif action == "drag":
                self.drag()
            elif action == "settings":
                self.reason = "settings-" + str(msg.get("action") or "")
                self.result = {"settings": str(msg.get("action") or ""), "values": msg.get("values")}
                self.window.destroy()
        except Exception as exc:
            print("Ask Me GTK message error: " + str(exc).replace("\n", " "), file=sys.stderr)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        modules = load_gtk()
    except (RuntimeError, OSError) as exc:
        return unavailable(exc)
    if args == ["--check"]:
        print("GTK3 and WebKit2 " + modules[4] + " available (" + os.environ.get("GDK_BACKEND", "default") + ").")
        return 0
    if len(args) != 2:
        return unavailable("usage: ask_popup_gtk.py spec.json out.json")
    try:
        spec = json.loads(Path(args[0]).read_text(encoding="utf-8-sig"))
        if not isinstance(spec.get("page"), str) or not spec["page"]:
            raise ValueError("spec.page is missing")
        popup = Popup(spec, args[1], modules)
        modules[2].main()
        return EXIT_UNAVAILABLE if popup.failed else 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return unavailable(exc)
    except Exception as exc:
        return unavailable("window initialization failed: " + str(exc))


if __name__ == "__main__":
    sys.exit(main())
