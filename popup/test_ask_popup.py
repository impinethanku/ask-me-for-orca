import base64
import html
import json
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import ask_config
import ask_md
import ask_popup
import ask_popup_question
import ask_settings
import live
import plugin_bridge
import manage_hooks
import opencode
import orca_tab
try:
    import lifecycle
except ImportError:  # v0.1.0 has no such module.
    lifecycle = None
from popup_session import PopupSession

WINDOWS = os.name == "nt"

# Run from an Orca chat, a test's popup answer would be sent into that chat.
os.environ.pop("ORCA_AGENT_SESSION_ID", None)

# Tests never write the record files of the folder they run from.
_RECORDS = tempfile.mkdtemp(prefix="ask_popup_test_")
manage_hooks.REGISTERED = Path(_RECORDS, "ask-popup.registered")
ask_config.LAST_CALL = Path(_RECORDS, "ask-popup.lastcall")
ask_config.LIVE = Path(_RECORDS, "live")
ask_config.HISTORY = Path(_RECORDS, "history")
manage_hooks.DISPLACED = plugin_bridge.DISPLACED = Path(_RECORDS, "displaced.json")
if lifecycle:
    lifecycle.ALIVE, lifecycle.DISABLED = Path(_RECORDS, "alive"), Path(_RECORDS, "disabled")


def tearDownModule():
    shutil.rmtree(_RECORDS, ignore_errors=True)

# Expected Stop classifier outcomes. PreToolUse bypasses this heuristic.
QUESTION_CASES = [
    ("Should I keep the existing export format?", True),
    ("Could you confirm the destination", True),
    ("Should I keep the working copy", True),
    ("Please select the destination folder.", True),
    ("Let me know whether to preserve the source.", True),
    ("**Can you review the table?**\n\n| Option | Size |\n| --- | --- |\n| A | 2 |", True),
    ("Would you prefer A or B？", True),
    ("The destination is ready.", False),
    ("I wondered whether to keep the old behavior.", False),
    ("See https://example.com/search?q=why?", False),
    ("> Is this still a question?\nI recorded the quote.", False),
    ('"Ready?"\nThat was the original label.', False),
    ("```text\nShould I run this?\n```\nThe code block is a fixture.", False),
    ("Hi! What can I help you with today?", False),
    ("기존 폴더를 유지할까요?", True),
    ("어느 버전을 사용할까요", True),
    ("배포할 경로를 알려 주세요.", True),
    ("기존 폴더도 확인 부탁드립니다.", True),
    ("**원본도 남겨 주실래요?**", True),
    ("경로를 확인했습니다.", False),
    ("> 어느 폴더로 옮길까요?\n이전 질문을 기록했습니다.", False),
    ("어떤 경로가 맞는지 조사했습니다.", False),
    # Requests that end with a period still need the user.
    ("Please approve the plan.", True),
    ("Waiting for your approval before I push.", True),
    ("I need your decision on the folder.", True),
    ("계획을 승인해 주세요.", True),
    ("검토 후 진행 여부 확인 바랍니다.", True),
    ("결정해 주시면 바로 진행하겠습니다.", True),
    # A question already settled in the same message is a report.
    ("Should I keep the old file?\nI went ahead and kept it, so no action is needed.", False),
    ("Please approve the plan.\nI already pushed it.", False),
    ("기존 폴더를 유지할까요?\n이미 유지하도록 적용했습니다.", False),
    ("어느 쪽으로 할까요?\n답이 없어 A로 진행했습니다.", False),
    # Done first, question last, or a plain note after the question: still a question.
    ("Applied the change.\nShould I also push it?", True),
    ("적용했습니다.\n다음으로 배포할까요?", True),
    ("배포할까요?\n테스트는 통과했습니다.", True),
    ("Should I use A?\nNote: B is also fine.", True),
    ("The approval flow is documented.", False),
]


class QuestionTests(unittest.TestCase):
    def test_classification(self):
        for text, expected in QUESTION_CASES:
            with self.subTest(text=text):
                self.assertEqual(ask_popup.is_question(text), expected)

    def test_chat_markdown_and_escaped_links(self):
        html = ask_md.to_html("| A | B |\n| -- | -- |\n| one | two |\n\n[open](https://example.com/a)\n\n<script>alert(1)</script>")
        self.assertIn("<table>", html)
        self.assertIn('data-open="https://example.com/a"', html)
        self.assertNotIn("<script>", html)

    def test_br_breaks_the_line_and_stays_text_in_code(self):
        html = ask_md.to_html("| A | B |\n| -- | -- |\n| **one** ([open](https://example.com/a))<br>C:\\a.txt<BR />two | `<br>` |")
        self.assertIn('>open</a>)<br><a class="a" href="#" data-open="C:\\a.txt">C:\\a.txt</a><br>two</td>', html)
        self.assertIn("<code>&lt;br&gt;</code>", html)
        self.assertEqual(ask_md.to_html("one<br>\ntwo<br><br>three"), "<p>one<br>two<br><br>three</p>")
        self.assertIn("&lt;br onclick=x&gt;", ask_md.inline("<br onclick=x>"))
        self.assertEqual(ask_md.plain("one<br>two `<br>`"), "one two <br>")
        self.assertTrue(ask_md.has_blocks("one<br>two"))
        self.assertTrue(ask_md.has_blocks('::orca-visual{file="v.html"}'))
        self.assertFalse(ask_md.has_blocks("one two"))


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
PNG_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()


class VisualImageTests(unittest.TestCase):
    """A visual names its picture files by path; the popup's frame can't open them, so the page gets them filled in."""
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ask_visual_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.chat, self.other = self.root / "chat", self.root / "other"
        (self.chat / "shots").mkdir(parents=True)
        self.other.mkdir()
        for path in (self.chat / "a.png", self.chat / "shots/my shot.png", self.other / "b.png"):
            path.write_bytes(PNG)
        env = patch.dict(os.environ, {"ORCA_CHAT_SCRATCH_DIR": str(self.chat)})
        env.start()
        self.addCleanup(env.stop)

    def visual(self, page):
        """The visual's sandbox and its page as the frame gets it."""
        (self.chat / "v.html").write_text(page, encoding="utf-8")
        out = ask_md.to_html('::orca-visual{file="v.html" title="T"}', "Open it in Orca.")
        match = re.search(r'<iframe sandbox="([^"]*)" srcdoc="([^"]*)">', out)
        return (match[1], html.unescape(match[2])) if match else out

    def test_local_pictures_are_filled_in(self):
        full, url = str(self.other / "b.png"), (self.other / "b.png").as_uri()
        pages = ('<img alt="x" src="%s">', "<img src='%s'>", '<p style="background:url(\'%s\')">',
                 '<p style="background:url(&quot;%s&quot;)">', '<svg><image href="%s"/></svg>', '<style>p{background:url( "%s" )}</style>')
        for name in ("a.png", "./a.png", "a.png?v=2", "shots/my shot.png", "shots/my%20shot.png", full, url):
            for page in pages:
                with self.subTest(name=name, page=page):
                    self.assertEqual(self.visual(page % name),
                                     ("", ask_md._LOCAL_ONLY + (page % PNG_URL).replace("&quot;", "")))
        self.assertEqual(self.visual("<img src=a.png><style>p{background:url(a.png)}</style>"),
                         ("", ask_md._LOCAL_ONLY + f"<img src={PNG_URL}><style>p{{background:url({PNG_URL})}}</style>"))

    def test_old_window_says_where_the_visual_is(self):
        for page in ("<p>hi</p>", '<img src="a.png">'):
            (self.chat / "v.html").write_text(page, encoding="utf-8")
            out = ask_md.page('Before\n\n::orca-visual{file="v.html" title="T"}\n\nAfter', missing_visual="Open it in Orca.")
            with self.subTest(page=page):
                self.assertNotIn("<iframe", out)
                self.assertIn('<div class="vis-cap">T</div><div class="vis-miss">Open it in Orca.</div>', out)
                self.assertIn("After", out)
        out = ask_md.page('> ::orca-visual{file="gone.html"}', missing_visual="Open it in Orca.")
        self.assertIn("Open it in Orca.", out)

    def test_other_sources_stay_and_scripts_still_run(self):
        (self.chat / "notes.txt").write_text("private", encoding="utf-8")
        for page in ('<img src="gone.png">', '<img src="notes.txt">', '<img src="https://example.com/a.png">',
                     '<img src="file://server/share/a.png">', '<img src="file://[">',
                     f'<img src="{PNG_URL}">', '<script src="https://cdn.jsdelivr.net/a.js"></script>', "<p>a.png</p>",
                     '<script>i.src="a.png"; new URL("a.png", location)</script>', '<!-- <img src="a.png"> -->',
                     '<pre>&lt;img src="a.png"&gt; url(a.png)</pre>', '<img alt="src=a.png url(a.png)">'):
            with self.subTest(page=page):
                self.assertEqual(self.visual(page), ("allow-scripts", page))

    def test_a_network_share_is_never_opened(self):
        with patch.object(ask_md.os.path, "isfile", return_value=True):
            for name in ("//host/s/a.png", "\\\\host\\s\\a.png", "\\/host/s/a.png", "/\\host/s/a.png", "%5C/host/s/a.png",
                         "file://host/s/a.png", "file:///%5C/host/s/a.png", "file:////host/s/a.png"):
                with self.subTest(name=name):
                    self.assertNotIn("host", ask_md._image_path(name, "chat").replace("\\", "/").split("chat/")[0])

    def test_a_filled_page_cannot_send_a_picture_out(self):
        for page in ('<link rel="stylesheet" href="http://x.test/?d=url(a.png)">', '<a href="http://x.test/?d=url(a.png)">x</a>',
                     '<video poster="http://x.test/?d=url(a.png)">', '<a x="1"href="http://x.test/?d= src=a.png">x</a>'):
            with self.subTest(page=page):
                self.assertEqual(self.visual(page), ("allow-scripts", page))
        sandbox, page = self.visual('<style>@import "http://x.test/?d=url(a.png)";</style>')
        self.assertEqual(sandbox, "")
        self.assertTrue(page.startswith(ask_md._LOCAL_ONLY))
        self.assertIn("default-src 'none'", ask_md._LOCAL_ONLY)
        ui = Path(ask_md.__file__).with_name("ask_ui.html").read_text(encoding="utf-8")
        self.assertIn("frame-src 'none'", ui)  # A clicked link opens nothing in the frame.

    def test_too_big_pictures_leave_a_note(self):
        with patch.object(ask_md, "MAX_IMAGES", len(PNG) + 40):
            self.assertEqual(self.visual('<img src="a.png">')[0], "")
            self.assertIn("Open it in Orca.", self.visual('<img src="a.png"><img src="a.png">'))


class ConfigTests(unittest.TestCase):
    def test_defaults_and_local_file(self):
        with tempfile.TemporaryDirectory() as directory:
            local = Path(directory, "test-settings.json")
            with patch.object(ask_config, "LOCAL", local), patch.object(ask_config, "HERE", local.parent):
                ask_config.save('{"WAIT_SEC": 200, "SKIP_FRONT": ["Code.exe"], "LANGUAGE": "ko"}')
                config, error = ask_config.load()
                self.assertIsNone(error)
                self.assertEqual(config["AWAY_SEC"], 180)
                self.assertEqual(config["SKIP_FRONT"], ["Code.exe"])
                self.assertEqual(config["LANGUAGE"], "ko")
                with self.assertRaises(ValueError):
                    ask_config.save('{"WAIT_SEC": 1501}')
                self.assertEqual(ask_config.load()[0], config)

    def test_settings_form_round_trip_and_refusals(self):
        import ask_settings
        with tempfile.TemporaryDirectory() as directory:
            local = Path(directory, "test-settings.json")
            local.write_text('{"WAIT_SEC": 1500, "LANGUAGE": "ko"}', encoding="utf-8")
            with patch.object(ask_config, "LOCAL", local), patch.object(ask_config, "HERE", local.parent):
                raw = ask_settings.to_form(ask_config.load()[0])
                # The window shows 1500 seconds as 25 minutes and a 0 as an unchecked switch.
                self.assertEqual((raw["WAIT_SEC"], raw["WAIT_SEC_unit"]), ("25", "m"))
                self.assertEqual((raw["IDLE_SKIP"], raw["IDLE_SKIP_unit"], raw["IDLE_SKIP_on"]), ("2", "m", True))
                raw.update(SKIP_FRONT='Code.exe\n\n orca \n"C:\\Apps\\ORCA.exe"', IDLE_SKIP_on=False,
                           FOCUS_APP="C:\\Program Files\\Orca\\Orca.exe")
                ask_config.save_values(ask_settings.from_form(raw, "ko"))
                saved = json.loads(local.read_text(encoding="utf-8"))
                # Keys already in the file stay even when equal to the defaults; app names in any form are stored one way.
                # Windows compares the front app as "code.exe"; macOS and Linux by the bare name. Orca, in any form, is
                # not kept: the switch decides for Orca.
                apps = ["Code.exe"] if os.name == "nt" else ["Code"]
                self.assertEqual(saved, {"WAIT_SEC": 1500, "LANGUAGE": "ko", "SKIP_FRONT": apps,
                                         "IDLE_SKIP": 0, "FOCUS_APP": "Orca"})
                self.assertEqual(ask_settings.from_form(dict(raw, AWAY_SEC="90", AWAY_SEC_unit="s"), "en")["AWAY_SEC"], 90)
                # Older form values without switches or units are read as seconds.
                old_form = {k: v for k, v in raw.items() if not k.endswith(("_on", "_unit"))}
                self.assertEqual(ask_settings.from_form(dict(old_form, WAIT_SEC="200", IDLE_SKIP="0"), "en")["WAIT_SEC"], 200)
                for key, value in [("WAIT_SEC", "0"), ("WAIT_SEC", "26"), ("AWAY_SEC", "x"), ("SKIP_FRONT", "a|b"),
                                   ("FOCUS_APP", "a?b"), ("ATTACH_DIR", "a|b")]:
                    with self.subTest(key=key, value=value), self.assertRaises(ask_config.SettingError) as caught:
                        ask_settings.from_form(dict(raw, **{key: value}), "en")
                    self.assertEqual(caught.exception.key, key)
                with self.assertRaises(ask_config.SettingError):  # A switch that is on needs a time.
                    ask_settings.from_form(dict(raw, IDLE_SKIP_on=True, IDLE_SKIP="0"), "en")

    def test_switch_for_other_chats_in_orca_is_on_unless_turned_off(self):
        import ask_settings
        with tempfile.TemporaryDirectory() as directory:
            local, old = Path(directory, "test-settings.json"), Path(directory, "old", "ask-popup.local.json")
            old.parent.mkdir()
            old.write_text('{"WAIT_SEC": 200, "SKIP_FRONT": ["orca"]}', encoding="utf-8")  # Saved before the switch.
            with patch.object(ask_config, "LOCAL", local), patch.object(ask_config, "HERE", local.parent), patch.object(plugin_bridge, "PENDING", local.parent / "orca-settings.pending.json"), \
                    patch.object(plugin_bridge.opencode, "refresh", lambda: None), \
                    patch.object(plugin_bridge.manage_hooks, "status", lambda _: {"others": [str(old.with_name("ask_popup.py"))]}):
                # An older Ask Me copy's settings, taken over on the first start, read as on.
                self.assertTrue(plugin_bridge.init({})["values"]["orcaOtherChats"])
                local.write_text(old.read_text(encoding="utf-8"), encoding="utf-8")
                self.assertTrue(ask_config.load()[0]["ORCA_OTHER_CHATS"])
                self.assertTrue(plugin_bridge.apply({})["values"]["orcaOtherChats"])
                self.assertFalse(plugin_bridge.apply({"orcaOtherChats": False})["values"]["orcaOtherChats"])
                # Not in the settings file: an older Ask Me refuses a key it doesn't know and drops the whole file,
                # skipped apps, folders and words included.
                self.assertNotIn("ORCA_OTHER_CHATS", json.loads(local.read_text(encoding="utf-8")))
                self.assertFalse(ask_config.load()[0]["ORCA_OTHER_CHATS"])
                self.assertFalse(plugin_bridge.apply({"language": "ko"})["values"]["orcaOtherChats"])  # Orca without it.
                # The settings window doesn't show the switch, so saving there keeps it as it was.
                raw = ask_settings.to_form(ask_config.load()[0])
                raw.pop("ORCA_OTHER_CHATS")
                ask_config.save_values(ask_settings.from_form(raw, "en"))
                self.assertFalse(ask_config.load()[0]["ORCA_OTHER_CHATS"])
                self.assertTrue(plugin_bridge.apply({"orcaOtherChats": True})["values"]["orcaOtherChats"])
                ask_config.save_values(ask_settings.from_form(raw, "en"))
                self.assertTrue(ask_config.load()[0]["ORCA_OTHER_CHATS"])
                # A copy that turned it off keeps it off when its settings are taken over.
                self.assertFalse(plugin_bridge.apply({"orcaOtherChats": False})["values"]["orcaOtherChats"])
                old.write_text(local.read_text(encoding="utf-8"), encoding="utf-8")
                marker = local.with_name(ask_config.OTHER_CHATS_OFF)
                marker.rename(old.parent / marker.name)
                local.unlink()
                self.assertFalse(plugin_bridge.init({})["values"]["orcaOtherChats"])
                self.assertFalse(ask_config.load()[0]["ORCA_OTHER_CHATS"])

    def test_orca_is_taken_off_the_app_list_in_every_saved_form(self):
        import ask_settings
        with tempfile.TemporaryDirectory() as directory:
            local, old = Path(directory, "test-settings.json"), Path(directory, "old", "ask-popup.local.json")
            old.parent.mkdir()
            with patch.object(ask_config, "LOCAL", local), patch.object(ask_config, "HERE", local.parent), patch.object(plugin_bridge, "PENDING", local.parent / "orca-settings.pending.json"), \
                    patch.object(plugin_bridge.opencode, "refresh", lambda: None), \
                    patch.object(plugin_bridge.manage_hooks, "status", lambda _: {"others": [str(old.with_name("ask_popup.py"))]}):
                for saved, kept in ((["orca.exe", "Code.exe"], ["Code.exe"]), (["Orca"], []),
                                    (["C:\\Program Files\\Orca\\Orca.exe", "/Applications/Orca.app", "Orca.app/",
                                      "/opt/Orca/orca-ide", "Orchestra"], ["Orchestra"])):
                    with self.subTest(saved=saved):
                        local.write_text(json.dumps({"SKIP_FRONT": saved}), encoding="utf-8")
                        self.assertEqual(ask_config.load()[0]["SKIP_FRONT"], kept)  # Read from the file.
                        ask_config.save_values({"SKIP_FRONT": saved})
                        self.assertEqual(json.loads(local.read_text(encoding="utf-8"))["SKIP_FRONT"], kept)  # Saved.
                # Orca's setting: the list in effect has no Orca.
                local.write_text("{}", encoding="utf-8")
                got = plugin_bridge.apply({"skipApps": "orca.exe\nCode.exe"})
                code = "Code.exe" if os.name == "nt" else "Code"
                self.assertEqual(got["values"]["skipApps"], code)
                # An older copy's settings taken over on the first start.
                local.unlink()
                old.write_text('{"SKIP_FRONT": ["Orca.app", "Code.exe"], "ORCA_OTHER_CHATS": false}', encoding="utf-8")
                taken = plugin_bridge.init({})["values"]
                self.assertEqual((taken["skipApps"], taken["orcaOtherChats"]), ("Code.exe", False))
                self.assertEqual(json.loads(local.read_text(encoding="utf-8"))["SKIP_FRONT"], ["Code.exe"])
                # The window's list of running apps never offers Orca.
                with patch.object(ask_settings, "visible_apps", lambda: ["Code", "Orca", "orca-ide"]):
                    self.assertEqual(ask_settings.running_apps(), ["Code"])
                    # The settings window: Orca can still be picked as the app "Answer in the app" brings forward.
                    with patch.object(ask_settings, "hooks", lambda *args: {}):
                        form = ask_popup.settings_spec(ask_settings.to_form(ask_config.load()[0]), "en",
                                                       Path(directory, "settings.json"))["form"]
                    self.assertEqual((form["apps"], form["focus_apps"]), (["Code"], ["Code", "Orca", "orca-ide"]))
        self.assertEqual(ask_config.default_values()["SKIP_FRONT"], [])
        self.assertTrue(ask_config.default_values()["ORCA_OTHER_CHATS"])

    def test_hook_status_finds_other_copies(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "settings.json")
            path.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [
                {"type": "command", "command": 'python "C:/old copy/ask_popup.py" stop'}]}]}}), encoding="utf-8")
            self.assertEqual(manage_hooks.status(path)["others"], ["C:/old copy/ask_popup.py"])
            manage_hooks.update(path, install=True)
            state = manage_hooks.status(path)
            self.assertTrue(all(state["ours"].values()))
            # Installing moves the other copy's registration here instead of adding a second set.
            self.assertEqual(state["others"], [])
            stop = json.loads(path.read_text(encoding="utf-8"))["hooks"]["Stop"]
            self.assertEqual(len(stop), 1)

    def test_install_moves_other_copies_in_both_formats(self):
        other = {"keep": 7, "hooks": {
            "Stop": [{"hooks": [{"type": "command", "command": "python C:/live/ask_popup.py stop", "timeout": 1600},
                                {"type": "command", "command": "notify"}]}],
            "PreToolUse": [{"matcher": "AskUserQuestion", "hooks": [
                {"type": "command", "command": "py", "args": ["D:/old/ask_popup.py", "pre"]}]},
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}],
            "UserPromptSubmit": [{"hooks": [{"type": "command", "command": 'python "C:/live/ask_popup.py" close'}]}]}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "settings.json")
            path.write_text(json.dumps(other), encoding="utf-8")
            for _ in range(3):
                manage_hooks.update(path, install=True)
                hooks = json.loads(path.read_text(encoding="utf-8"))["hooks"]
                popup = [h for e in hooks.values() for g in e for h in g["hooks"] if manage_hooks.hook_path(h)]
                self.assertEqual(len(popup), 4)
                if os.name == "nt":  # Windows hooks pass the script in args; macOS and Linux in one command line.
                    self.assertTrue(all(h["args"][0] == str(manage_hooks.SCRIPT) for h in popup))
                else:
                    self.assertTrue(all("args" not in h and shlex.split(h["command"])[1] == str(manage_hooks.SCRIPT)
                                        for h in popup))
                rest = sorted(h["command"] for e in hooks.values() for g in e for h in g["hooks"] if not manage_hooks.hook_path(h))
                self.assertEqual(rest, ["guard", "notify"])
            manage_hooks.update(path, install=False)
            self.assertEqual(manage_hooks.status(path)["others"], [])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["keep"], 7)


class BridgeInitTests(unittest.TestCase):
    """init takes an older copy's settings only once, so they must be in PENDING before the local file is saved."""

    def init(self, directory, save=None):
        here, old = Path(directory, "app"), Path(directory, "old")
        here.mkdir(exist_ok=True)
        old.mkdir()
        Path(old, "ask-popup.local.json").write_text(json.dumps({"LANGUAGE": "ko", "SKIP_FRONT": ["Code.exe"]}),
                                                     encoding="utf-8")
        with patch.object(ask_config, "LOCAL", here / "ask-popup.local.json"), patch.object(ask_config, "HERE", here), \
                patch.object(plugin_bridge, "PENDING", here / "orca-settings.pending.json", create=True), \
                patch.object(plugin_bridge.ask_config, "save_values", save or ask_config.save_values), \
                patch.object(plugin_bridge.manage_hooks, "status", lambda _: {"others": [str(old / "ask_popup.py")]}), \
                patch.object(plugin_bridge.opencode, "refresh", lambda: None):
            return plugin_bridge.init({})

    def test_what_init_takes_is_in_pending_before_the_local_file(self):
        with tempfile.TemporaryDirectory() as directory:
            local, pending = Path(directory, "app", "ask-popup.local.json"), Path(directory, "app", "orca-settings.pending.json")
            seen = []
            real = ask_config.save_values

            def save(values):
                seen.append((json.loads(pending.read_text(encoding="utf-8")), local.exists()))
                real(values)

            handed = self.init(directory, save)
            self.assertEqual((handed["values"]["language"], handed["values"]["skipApps"]), ("ko", "Code.exe"))
            self.assertEqual(seen, [(handed, False)])
            self.assertEqual(json.loads(pending.read_text(encoding="utf-8")), handed)
            self.assertEqual(json.loads(local.read_text(encoding="utf-8"))["LANGUAGE"], "ko")
            self.assertEqual(sorted(path.name for path in Path(directory, "app").iterdir()), [local.name, pending.name])

    def test_init_says_which_orca_profile_and_none_for_the_default_one(self):
        for profile in (str(Path(tempfile.gettempdir(), "orca-profile")), None):
            with tempfile.TemporaryDirectory() as directory:
                env = {key: value for key, value in os.environ.items() if key != "ORCA_USER_DATA_PATH"}
                if profile:
                    env["ORCA_USER_DATA_PATH"] = profile
                with patch.dict(os.environ, env, clear=True):
                    handed = self.init(directory)
                pending = json.loads(Path(directory, "app", "orca-settings.pending.json").read_text(encoding="utf-8"))
                self.assertIn("profile", pending)  # Present for the default profile too: versions before this wrote none.
                self.assertEqual((handed["profile"], pending["profile"]), (profile, profile))

    def test_init_saves_nothing_when_pending_cannot_be_written(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "app", "orca-settings.pending.json").mkdir(parents=True)  # A folder in its place.
            with self.assertRaises(OSError):
                self.init(directory)
            self.assertEqual([path.name for path in Path(directory, "app").iterdir()], ["orca-settings.pending.json"])


class SessionTests(unittest.TestCase):
    def test_duplicate_sessions_app_reply_and_stale_pid(self):
        sid, other_sid = uuid4().hex, uuid4().hex
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            stale = temp / f"claude_ask_popup_{sid}.pid"
            stale.write_text(str(os.getpid()), encoding="ascii")
            env = dict(os.environ, TEMP=directory, TMP=directory, ASK_POPUP_LASTCALL=str(ask_config.LAST_CALL))
            with patch("popup_session.tempfile.gettempdir", return_value=directory):
                with PopupSession(sid) as first, PopupSession(other_sid) as other:
                    self.assertIsNotNone(first)
                    self.assertIsNotNone(other)
                    with PopupSession(sid) as duplicate:
                        self.assertIsNone(duplicate)
                    result = subprocess.run(
                        [sys.executable, str(ask_config.HERE / "ask_popup.py"), "close"],
                        input=json.dumps({"session_id": sid}), text=True, capture_output=True,
                        timeout=5, env=env,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(first.cancelled())
                    self.assertFalse(other.cancelled())
                    self.assertEqual(stale.read_text(encoding="ascii"), str(os.getpid()))
                with PopupSession(sid) as later:
                    self.assertFalse(later.cancelled())

    def test_hook_reply_contracts(self):
        config = json.loads(ask_config.DEFAULTS.read_text(encoding="utf-8"))
        session_id = uuid4().hex
        question = "Keep the source?"
        tool_input = {"questions": [{"question": question}], "other": True}
        data = {"tool_name": "AskUserQuestion", "tool_input": tool_input}
        output = io.StringIO()
        with patch.multiple(ask_popup, create=True, config=config, data=data, mode="pre"):
            with patch.object(ask_popup, "show", return_value={"answers": {question: "Yes"}}):
                with redirect_stdout(output):
                    self.assertEqual(ask_popup.handle(session_id), 0)
        reply = json.loads(output.getvalue())["hookSpecificOutput"]
        self.assertEqual(reply["permissionDecision"], "allow")
        self.assertEqual(reply["updatedInput"], tool_input | {"answers": {question: "Yes"}})

        output = io.StringIO()
        with patch.multiple(ask_popup, create=True, config=config,
                            data={"last_assistant_message": question}, mode="stop"):
            with patch.object(ask_popup, "show", return_value={"answer": "Yes\nKeep it."}):
                with redirect_stderr(output):
                    self.assertEqual(ask_popup.handle(session_id), 2)
        self.assertIn("> Popup reply:\n> Yes\n> Keep it.", output.getvalue())


class PopupReplyTests(unittest.TestCase):
    """A popup answer goes into its Orca chat as the user's own message; else the old exit 2."""
    CHAT = "chat-1234"
    QUESTION = "Keep the source?"

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.sid = uuid4().hex
        self.calls = []
        self.results = []
        self.config = json.loads(ask_config.DEFAULTS.read_text(encoding="utf-8"))
        self.config.update(LANGUAGE="en", ATTACH_DIR=self.directory.name, BOARD_SYNC=False)

    def fake_run(self, command, **kwargs):
        self.calls.append((command, kwargs))
        result = self.results.pop(0)
        if isinstance(result, BaseException):
            raise result
        out = result if isinstance(result, str) else json.dumps(result)
        kwargs["stdout"].write(out.encode("utf-8"))
        return subprocess.CompletedProcess(command, 0)

    ACCEPTED = {"ok": True, "result": {"status": "accepted"}}

    @staticmethod
    def failed(message, request=None):
        return {"ok": False, "error": {"code": "x", "message": message,
                                       "data": {"orchestrationRequestId": request} if request else None}}

    MAYBE = "Lost. The message may have been accepted. Rerun the exact command with `--retry-request req-1`."

    def stop(self, got, results=(), chat=CHAT, exe="orca", runs="itself"):
        """runs: the Claude session Orca records for the chat; by default the one that asked."""
        self.results = list(results)
        record = self.sid if runs == "itself" else runs
        env = {"ORCA_CLI_COMMAND": exe}
        if chat:
            env["ORCA_AGENT_SESSION_ID"] = chat
        err = io.StringIO()
        with patch.dict(os.environ, env), \
                patch.multiple(ask_popup, create=True, config=self.config, mode="stop",
                               data={"last_assistant_message": self.QUESTION, "session_id": self.sid, "cwd": ""},
                               BS=str(Path(self.directory.name, "sent.json"))), \
                patch.object(ask_popup, "show", return_value=got), \
                patch.object(ask_popup, "board_clear"), \
                patch.object(ask_popup.subprocess, "run", self.fake_run), \
                patch.object(ask_popup.orca_tab, "claude_session", return_value=record, create=True), \
                redirect_stderr(err), redirect_stdout(io.StringIO()):
            code = ask_popup.handle(self.sid)
        return code, err.getvalue()

    def assert_old_way(self, result, answer="Yes"):
        code, err = result
        self.assertEqual(code, 2)
        self.assertIn(f"The user answered in the popup: {answer}", err)

    def test_the_answer_is_sent_as_written(self):
        for answer in ("Yes", 'say "no" and \'yes\'', "`cmd` $HOME %PATH% & | ^ !x!", "one\ntwo\r\n\r\nthree",
                       "네, 그대로 두세요 🙂", "-n", "--help", "--now", "a=b", "trailing\\", "  spaced  ",
                       "look\r\n\r\nAttached: C:\\a b\\shot_1.png"):
            with self.subTest(answer=answer):
                self.calls = []
                self.assertEqual(self.stop({"answer": answer}, [self.ACCEPTED]), (0, ""))
                (command, kwargs), = self.calls
                self.assertEqual(command, ["orca", "agent", "send", f"--id=orca_session_id:{self.CHAT}",
                                           f"--text={answer}", "--json"])
                self.assertFalse(kwargs.get("shell"))

    def test_prefixed_chat_id(self):
        self.stop({"answer": "Yes"}, [self.ACCEPTED], chat=f"orca_session_id:{self.CHAT}")
        self.assertIn(f"--id=orca_session_id:{self.CHAT}", self.calls[0][0])

    def test_outside_orca_keeps_the_old_way(self):
        self.assert_old_way(self.stop({"answer": "Yes"}, chat=""))
        self.assertEqual(self.calls, [])

    def test_board_answer_and_board_resend_keep_the_old_way(self):
        code, err = self.stop({"answer": "Yes", "_board": True})
        self.assertEqual(code, 2)
        with patch.object(ask_popup, "board_resend", return_value="again"):
            self.assertEqual(self.stop(None)[0], 2)
        self.assertEqual(self.calls, [])

    def test_group_room_is_never_sent_to(self):
        self.assert_old_way(self.stop({"answer": "Yes"}, chat="bot-group-member-1"))
        self.assertEqual(self.calls, [])

    def test_no_answer_sends_nothing(self):
        for got in (None, {}, {"answer": ""}, {"skip": True}, {"closed": True}, {"draft": "C:/d.txt"}):
            with self.subTest(got=got):
                self.assertEqual(self.stop(got), (0, ""))
        self.assert_old_way(self.stop({"answer": " \n "}), " \n ")  # A blank answer is not a chat message.
        self.assertEqual(self.calls, [])

    def test_refused_or_unreachable_keeps_the_old_way(self):
        for result in (self.failed("Terminal agents are refused. Nothing was sent."),
                       self.failed("Orca is not running."), FileNotFoundError("orca")):
            with self.subTest(result=result):
                self.calls = []
                self.assert_old_way(self.stop({"answer": "Yes"}, [result]))
                self.assertEqual(len(self.calls), 1)

    @unittest.skipUnless(WINDOWS, "Windows only")
    def test_a_cmd_script_is_not_given_the_text(self):
        self.assert_old_way(self.stop({"answer": "a & b"}, exe="C:/x/orca.cmd"), "a & b")
        self.assertEqual(self.calls, [])

    def test_the_time_limit_holds_while_a_child_keeps_the_output(self):
        """The stand-in for orca (a script named "agent") leaves a process that holds its output for 9 seconds."""
        Path(self.directory.name, "agent").write_text(
            "import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(9)'], stdout=sys.stdout, cwd=sys.prefix)\n"
            "time.sleep(9)\n", encoding="utf-8")
        before = os.getcwd()
        self.addCleanup(os.chdir, before)
        os.chdir(self.directory.name)
        start = time.monotonic()
        with patch.multiple(ask_popup, create=True, SEND_SECONDS=1, mode="stop"), \
                patch.object(ask_popup, "orca_exe", return_value=sys.executable):
            self.assertEqual(ask_popup.send_to_chat(self.CHAT, "Yes"), "unknown")
        self.assertLess(time.monotonic() - start, 7)
        os.chdir(before)

    def test_lost_reply_is_replayed_not_resent(self):
        self.assertEqual(self.stop({"answer": "Yes"}, [self.failed(self.MAYBE, "req-1"), self.ACCEPTED]), (0, ""))
        first, second = (command for command, _ in self.calls)
        self.assertEqual(second, first + ["--retry-request=req-1"])

    def test_replay_saying_nothing_was_sent_keeps_the_old_way(self):
        self.assert_old_way(self.stop({"answer": "Yes"}, [
            self.failed(self.MAYBE, "req-1"), self.failed("Busy. Nothing was sent.")]))

    def test_unknown_outcome_is_saved_and_not_delivered_twice(self):
        timeout = subprocess.TimeoutExpired("orca", 90)
        for results in ([timeout], ["garbage"], [{"ok": True, "result": {}}],
                        [self.failed(self.MAYBE, "req-1"), timeout],
                        [self.failed(self.MAYBE, "req-1"), self.failed("No receipt for req-1.")],
                        [self.failed(self.MAYBE, "req-1"), self.failed(self.MAYBE, "req-1")]):
            with self.subTest(results=results):
                self.calls = []
                for old in Path(self.directory.name).glob("draft_*.txt"):
                    old.unlink()
                count = len(results)
                code, err = self.stop({"answer": "Secret answer"}, results)
                self.assertEqual((code, len(self.calls)), (2, count))
                saved, = Path(self.directory.name).glob("draft_*.txt")
                self.assertIn("Secret answer", saved.read_text(encoding="utf-8-sig"))
                self.assertIn(str(saved), err)
                self.assertNotIn("Secret answer", err)

    def test_unknown_outcome_without_a_file_gives_the_answer_the_old_way(self):
        with patch.object(ask_popup, "save_late_answer", return_value=""):
            self.assert_old_way(self.stop({"answer": "Yes"}, [subprocess.TimeoutExpired("orca", 90)]))

    def test_a_child_claude_or_an_unknown_record_keeps_the_old_way(self):
        """A child claude inherits the chat's id but has its own session."""
        for runs in (uuid4().hex, None, ""):
            with self.subTest(runs=runs):
                self.assert_old_way(self.stop({"answer": "Yes"}, runs=runs))
        self.assertEqual(self.calls, [])

    def drafts(self):
        return [path.read_text(encoding="utf-8-sig") for path in Path(self.directory.name).glob("draft_*.txt")]

    def test_the_answer_is_on_disk_while_it_is_being_sent(self):
        """The hook's time limit can end it mid-send."""
        for result, left in ((self.ACCEPTED, 0), (self.failed("Refused. Nothing was sent."), 0),
                             (KeyboardInterrupt(), 1)):
            with self.subTest(result=result):
                during = []
                run = self.fake_run

                def look(command, **kwargs):
                    during.extend(self.drafts())
                    return run(command, **kwargs)

                with patch.object(self, "fake_run", look):
                    try:
                        self.stop({"answer": "Keep me"}, [result])
                    except KeyboardInterrupt:  # Stands for the hook being killed.
                        pass
                self.assertEqual((len(during), len(self.drafts())), (1, left))
                self.assertIn("Keep me", during[0])

    def test_a_draft_saved_before_is_not_removed(self):
        draft = Path(self.directory.name, "draft_earlier.txt")
        draft.write_text("earlier", encoding="utf-8")
        self.assertEqual(self.stop({"answer": "Yes", "draft": str(draft)}, [self.ACCEPTED]), (0, ""))
        self.assertEqual(self.drafts(), ["earlier"])

    def test_the_session_orca_records_for_a_chat(self):
        import sqlite3
        folder = Path(self.directory.name, "orca")
        folder.mkdir()
        self.assertIsNone(orca_tab.claude_session("a", folder))  # No file.
        connection = sqlite3.connect(folder / "agent-session-domain.db")
        self.addCleanup(connection.close)
        self.assertIsNone(orca_tab.claude_session("a", folder))  # No table.
        connection.execute("CREATE TABLE agent_session_records (session_id TEXT, adopted_native_id TEXT)")
        connection.execute("INSERT INTO agent_session_records VALUES ('a', 'claude-1'), ('b', NULL)")
        connection.commit()
        self.assertEqual(orca_tab.claude_session("a", folder), "claude-1")
        for chat in ("b", "c"):
            self.assertIsNone(orca_tab.claude_session(chat, folder))
        connection.close()

    def test_the_sent_message_close_hook_leaves_other_chats_alone(self):
        """The message runs this chat's UserPromptSubmit close hook, during the send or after it."""
        other = uuid4().hex
        spec = {"mode": "text", "text": "Other?"}
        live.put(other, spec, "Bot")
        self.addCleanup(live.remove, other)
        before = live.path(other, "json").read_bytes()

        def close():
            with patch.multiple(ask_popup, create=True, config=self.config, mode="close",
                                data={"hook_event_name": "UserPromptSubmit"}), \
                    patch.object(ask_popup, "board_clear"):
                self.assertEqual(ask_popup.handle(self.sid), 0)

        with PopupSession(other) as open_popup:
            run = self.fake_run

            def run_and_close(command, **kwargs):
                close()
                return run(command, **kwargs)

            with patch.object(self, "fake_run", run_and_close):
                self.assertEqual(self.stop({"answer": "Yes"}, [self.ACCEPTED]), (0, ""))
            close()
            self.assertFalse(open_popup.cancelled())
        self.assertEqual(live.path(other, "json").read_bytes(), before)


class FakeWindow:
    """Stands in for the popup window process: stays open until killed, shows nothing."""
    returncode = None

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = 1

    def wait(self):
        return self.returncode


class BoardTests(unittest.TestCase):
    """BOARD_SYNC: an answer counts only for the question asked now."""

    def board(self, directory, session_id):
        board = Path(directory, "board_ask")
        return dict(BOARD=str(board), BQ=str(board / f"{session_id}.json"),
                    BA=str(board / f"{session_id}.answer.json"), BS=str(board / "sent" / f"{session_id}.json"),
                    LOG=str(Path(directory, "log.txt")))

    def test_stale_answers_are_ignored(self):
        config = json.loads(ask_config.DEFAULTS.read_text(encoding="utf-8")) | {"BOARD_SYNC": True}
        with tempfile.TemporaryDirectory() as directory:
            paths = self.board(directory, "s1")
            with patch.multiple(ask_popup, create=True, config=config, mode="pre",
                                data={"session_id": "s1", "cwd": ""}, **paths):
                answer = Path(paths["BA"])
                ask_popup.board_put({"mode": "questions", "questions": [{"question": "New?"}]}, True)
                qid = json.loads(Path(paths["BQ"]).read_text(encoding="utf-8"))["qid"]
                for stale in ({"answers": {"Old?": "yes"}}, {"qid": "other", "answers": {"New?": "yes"}},
                              {"answer": "text for a text question"}):
                    with self.subTest(stale=stale):
                        answer.write_text(json.dumps(stale), encoding="utf-8")
                        self.assertIsNone(ask_popup.board_answer())
                        self.assertFalse(answer.exists())  # A stale file is removed so it can't match later.
                answer.write_text(json.dumps({"answers": {"New?": "yes"}}), encoding="utf-8")
                os.utime(answer, (1, 1))  # Written before the question was asked.
                self.assertIsNone(ask_popup.board_answer())
                for good in ({"answers": {"New?": "yes"}}, {"qid": qid, "answers": {"New?": "yes"}}):
                    answer.write_text(json.dumps(good), encoding="utf-8")
                    self.assertEqual(ask_popup.board_answer()["answers"], {"New?": "yes"})
                ask_popup.board_put({"mode": "text", "text": "Next?"}, True)
                answer.write_text(json.dumps({"answers": {"New?": "late"}}), encoding="utf-8")
                self.assertIsNone(ask_popup.board_answer())
                answer.write_text(json.dumps({"answer": "ok"}), encoding="utf-8")
                self.assertEqual(ask_popup.board_answer(), {"answer": "ok"})
                # The board answers by the question's text; a popup for another agent wants the order.
                ask_popup.board_put({"mode": "questions", "indexed": True, "questions": [{"question": "A?"}, {"question": "B?"}]}, True)
                answer.write_text(json.dumps({"qid": ask_popup.ASKED["qid"], "answers": {"A?": "1", "B?": "2"}}), encoding="utf-8")
                self.assertEqual(ask_popup.board_answer()["answers"], {"0": "1", "1": "2"})
                ask_popup.board_put({"mode": "questions", "indexed": True, "questions": [{"question": "A?"}, {"question": "A?"}]}, True)
                self.assertFalse(json.loads(Path(ask_popup.BQ).read_text(encoding="utf-8"))["answerable"])

    def test_pre_hook_output_skips_a_late_answer_to_the_previous_question(self):
        """The real hook path: a late board answer for the earlier question arrives first and must not be used."""
        import threading
        config = json.loads(ask_config.DEFAULTS.read_text(encoding="utf-8")) | {"BOARD_SYNC": True}
        session_id = uuid4().hex
        tool_input = {"questions": [{"question": "Second question?", "options": [{"label": "B"}]}]}
        data = {"tool_name": "AskUserQuestion", "tool_input": tool_input, "session_id": session_id, "cwd": ""}
        with tempfile.TemporaryDirectory() as directory:
            paths = self.board(directory, session_id)

            def board_app():
                question = Path(paths["BQ"])
                deadline = time.monotonic() + 10
                while not question.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                Path(paths["BA"]).write_text(json.dumps({"answers": {"First question?": "late A"}}), encoding="utf-8")
                time.sleep(0.6)  # The hook polls every 0.2 s, so it has seen and dropped the late answer by now.
                qid = json.loads(question.read_text(encoding="utf-8"))["qid"]
                Path(paths["BA"]).write_text(json.dumps({"qid": qid, "answers": {"Second question?": "B"}}), encoding="utf-8")

            output = io.StringIO()
            with patch.multiple(ask_popup, create=True, config=config, data=data, mode="pre", **paths), \
                    patch.object(ask_config, "LAST_CALL", Path(directory, "lastcall")), \
                    patch.object(ask_popup, "idle_sec", return_value=0), patch.object(ask_popup, "front_exe", return_value=""), \
                    patch.object(ask_popup, "away_supported", return_value=False), \
                    patch.object(ask_popup.subprocess, "Popen", FakeWindow), redirect_stdout(output):
                worker = threading.Thread(target=board_app, daemon=True)
                worker.start()
                self.assertEqual(ask_popup.handle(session_id), 0)
                worker.join(5)
            reply = json.loads(output.getvalue())["hookSpecificOutput"]
            self.assertEqual(reply["updatedInput"]["answers"], {"Second question?": "B"})
            self.assertIn("board answer ignored: answers a different question", Path(paths["LOG"]).read_text(encoding="utf-8"))


class InstallTests(unittest.TestCase):
    def test_merge_idempotently_remove_ours_and_backup(self):
        with tempfile.TemporaryDirectory(prefix="Ask Me ") as directory:
            path = Path(directory, "settings.json")
            original = ('{ "keep": 42, "hooks": { "SessionStart": [], "Stop": '
                        '[{"hooks": [{"type": "command", "command": "other"}]}] }}').encode()
            path.write_bytes(original)
            msg = manage_hooks.update(path, install=True)
            self.assertIn("Backup", msg)
            self.assertEqual(next(path.parent.glob("*.bak")).read_bytes(), original)
            settings = json.loads(path.read_bytes())
            self.assertEqual(settings["hooks"]["PreToolUse"][0]["matcher"], "AskUserQuestion")
            self.assertTrue(settings["hooks"]["Stop"][1]["hooks"][0]["asyncRewake"])
            self.assertEqual(manage_hooks.update(path, install=True), "No changes needed.")
            manage_hooks.update(path, install=False)
            self.assertEqual(json.loads(path.read_bytes()), json.loads(original))

    def test_removes_only_same_copy_of_legacy_hook(self):
        same = {"type": "command", "command": f'python "{manage_hooks.SCRIPT}" stop'}
        other = {"type": "command", "command": 'python "C:/another/ask_popup.py" stop'}
        settings = {"hooks": {"Stop": [{"matcher": "*", "hooks": [same, other]}]}}
        manage_hooks.merge(settings, install=False)
        self.assertEqual(settings["hooks"]["Stop"], [{"matcher": "*", "hooks": [other]}])


def copy_of_popup(directory):
    """A private copy of this folder's code, so a test can give it its own records."""
    target = Path(directory, "app")
    shutil.copytree(ask_config.HERE, target, ignore=shutil.ignore_patterns(
        "__pycache__", "wv2", "*.woff2", "ask-popup.local.json", "live", "history", "alive", "disabled", "ask_popup.off"))
    return target


# The real hook entry point, with the window itself replaced: nothing can appear on screen.
HOOK = """import json, sys, ask_popup
ask_popup.front_exe = lambda: ''
ask_popup.idle_sec = lambda: 0
def window(spec, *a, **k):
    open('opened', 'a').write('x')
    return json.loads(open('window.json').read()) if __import__('os').path.exists('window.json') else None
ask_popup.run_ui = window
sys.exit(ask_popup.main())"""


class HookProcessTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.app = copy_of_popup(self.directory.name)
        self.sid = uuid4().hex

    def tearDown(self):
        self.directory.cleanup()

    def hook(self, mode, data, window=None):
        if window is not None:
            (self.app / "window.json").write_text(json.dumps(window), encoding="utf-8")
        env = dict(os.environ, TEMP=self.directory.name, TMP=self.directory.name, USERPROFILE=self.directory.name)
        env.pop("ASK_POPUP_LASTCALL", None)
        result = subprocess.run([sys.executable, "-B", "-c", HOOK, mode], cwd=self.app, env=env, text=True,
                                input=json.dumps({"session_id": self.sid, "cwd": "C:/work/demo", **data}),
                                capture_output=True, timeout=30, encoding="utf-8")
        return result

    def history(self):
        return [json.loads(path.read_text(encoding="utf-8")) for path in sorted((self.app / "history").glob("*.json"))]

    PRE = {"tool_name": "AskUserQuestion", "tool_input": {"questions": [{"question": "Keep it?"}]}}
    STOP = {"last_assistant_message": "Done.\nShould I delete the folder?"}

    def test_every_popup_is_remembered_and_none_stays_open(self):
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID="chat-1"):
            for window in ({"closed": True}, {"timeout": True, "draft": "C:/d.txt"}, {"answers": {"Keep it?": "yes"}}):
                self.hook("pre", self.PRE, window)
                self.assertEqual(list((self.app / "live").glob("*.json")), [])
        past = self.history()
        self.assertEqual([entry["draft"] for entry in past], ["", "C:/d.txt", ""])
        self.assertEqual({(entry["text"], entry["who"], entry["chat"]) for entry in past}, {("Keep it?", "demo", "chat-1")})

    def test_history_keeps_the_newest(self):
        with patch.object(ask_config, "HISTORY", self.app / "history"):
            for number in range(live.KEEP + 3):
                live.remember({"mode": "text", "text": f"Keep {number}?"}, "demo", "", "")
                time.sleep(0.002)
        past = self.history()
        self.assertEqual((len(past), past[0]["text"]), (live.KEEP, "Keep 3?"))

    def test_equal_question_texts_are_left_to_claude_code(self):
        twice = {"tool_name": "AskUserQuestion", "tool_input": {"questions": [
            {"question": "Which one?", "header": "A"}, {"question": "Which one?", "header": "B"}]}}
        result = self.hook("pre", twice, {"answers": {"Which one?": "only one of two"}})
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertFalse((self.app / "opened").exists())
        self.assertEqual(self.history(), [])

    def test_ask_closed_before_session_registration_does_not_open(self):
        late = """import pathlib, time, ask_popup
enter = ask_popup.PopupSession.__enter__
def delayed(self):
    pathlib.Path('ready').touch()
    while not pathlib.Path('release').exists():
        time.sleep(0.02)
    return enter(self)
ask_popup.PopupSession.__enter__ = delayed
"""
        env = dict(os.environ, TEMP=self.directory.name, TMP=self.directory.name, USERPROFILE=self.directory.name)
        child = subprocess.Popen([sys.executable, "-B", "-c", late + HOOK, "ask"], cwd=self.app, env=env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            child.stdin.write(json.dumps({"session_id": self.sid, "cwd": "", "reply": False,
                                          "questions": [{"question": "Wait?"}]}))
            child.stdin.close()
            deadline = time.monotonic() + 10
            while not (self.app / "ready").exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue((self.app / "ready").exists())
            self.assertEqual(self.hook("close", {}).returncode, 0)
            (self.app / "release").touch()
            self.assertEqual(child.wait(timeout=10), 0)
            self.assertFalse((self.app / "opened").exists())
        finally:
            (self.app / "release").touch()
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            child.stdout.close()
            child.stderr.close()

    def test_plugin_turned_off_means_silence(self):
        (self.app / "disabled").touch()
        for mode, data in (("pre", self.PRE), ("stop", self.STOP)):
            result = self.hook(mode, data, {"answer": "x", "answers": {"Keep it?": "x"}})
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertFalse((self.app / "opened").exists())
        self.assertEqual(self.history(), [])

    def test_paused_means_no_popup(self):
        (self.app / "ask_popup.off").touch()
        self.hook("stop", self.STOP)
        self.assertEqual(self.history(), [])
        self.assertFalse((self.app / "opened").exists())

    def test_wrong_value_does_not_block_the_pause(self):
        env = dict(os.environ, ASK_POPUP_CLAUDE_SETTINGS=str(self.app / "claude.json"))

        def apply(values):
            out = subprocess.run([sys.executable, "-B", "plugin_bridge.py", "apply"], cwd=self.app, env=env,
                                 input=json.dumps(values), capture_output=True, text=True, encoding="utf-8", timeout=30)
            return json.loads(out.stdout)

        result = apply({"paused": True, "focusApp": "a?b", "language": "ko"})
        self.assertIn("focusApp", result["errors"])
        self.assertTrue((self.app / "ask_popup.off").exists(), "the hooks still pop although pause was asked")
        self.assertEqual((result["paused"], result["language"]), (True, "en"))  # What is in effect.
        self.assertFalse(apply({"paused": False, "focusApp": "a?b"})["paused"])
        with patch.object(plugin_bridge.ask_settings, "set_paused") as pause:
            apply({"language": "ko"})
        pause.assert_not_called()  # Saving other settings leaves the switch alone.
        self.assertFalse((self.app / "ask_popup.off").exists())


class RestoreTests(unittest.TestCase):
    """Connect and disconnect leave the person's hooks in the groups and order they had."""

    OLD = "python \"{}\" {}"

    def round_trip(self, hooks, edit=None):
        with tempfile.TemporaryDirectory() as directory:
            old = Path(directory, "old", "ask_popup.py")
            old.parent.mkdir()
            old.touch()
            text = json.dumps({"model": "x", "hooks": hooks}).replace("OLD", old.as_posix())
            path = Path(directory, "settings.json")
            path.write_text(text, encoding="utf-8")
            expected = json.loads(text)
            with patch.dict(os.environ, ASK_POPUP_CLAUDE_SETTINGS=str(path)), \
                    patch.object(manage_hooks, "DISPLACED", Path(directory, "displaced.json")), \
                    patch.object(plugin_bridge, "DISPLACED", Path(directory, "displaced.json"), create=True):
                plugin_bridge.install({})
                plugin_bridge.install({})  # Again: nothing moves and nothing is doubled.
                installed = json.loads(path.read_text(encoding="utf-8"))
                if edit:
                    edit(installed)
                    edit(expected)
                    path.write_text(json.dumps(installed), encoding="utf-8")
                plugin_bridge.uninstall({})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), expected)
            return installed

    @staticmethod
    def command(text):
        return {"type": "command", "command": text}

    def test_shared_group_keeps_its_order(self):
        c = self.command
        installed = self.round_trip({
            "Stop": [{"hooks": [c("before"), c("python \"OLD\" stop"), c("after")]}, {"hooks": [c("last")]}],
            "PreToolUse": [{"matcher": "AskUserQuestion", "hooks": [c("python \"OLD\" pre"), c("notify")]},
                           {"matcher": "Bash", "hooks": [c("guard")]}]})
        self.assertEqual([h["command"] for h in installed["hooks"]["Stop"][0]["hooks"]][::2], ["before", "after"])
        self.assertEqual(len(installed["hooks"]["Stop"]), 2)

    def test_own_group_returns_to_its_place(self):
        c = self.command
        self.round_trip({"Stop": [{"hooks": [c("first")]}, {"hooks": [c("python \"OLD\" stop")]},
                                  {"hooks": [c("last")]}]})

    def test_two_registrations_of_the_old_copy(self):
        c = self.command
        self.round_trip({"Stop": [{"hooks": [c("python \"OLD\" stop")]}, {"hooks": [c("x")]},
                                  {"hooks": [c("y"), {**c("python \"OLD\" stop"), "timeout": 9}]}]})

    def test_later_changes_stay(self):
        def edit(settings):
            settings["model"] = "changed"
            settings["hooks"]["Stop"][0]["hooks"].append(self.command("added later"))
            settings["hooks"].setdefault("Notification", []).append({"hooks": [self.command("mine")]})

        self.round_trip({"Stop": [{"hooks": [self.command("python \"OLD\" stop"), self.command("keep")]}]}, edit)

    def test_a_record_that_cannot_be_read_stops_the_removal(self):
        with tempfile.TemporaryDirectory() as directory:
            settings, saved = Path(directory, "settings.json"), Path(directory, "displaced.json")
            settings.write_text("{}", encoding="utf-8")
            saved.mkdir()  # Reading it fails, as it does while another program holds the file.
            with patch.object(manage_hooks, "DISPLACED", saved), self.assertRaises(OSError):
                manage_hooks.change(settings, False)
            self.assertEqual(settings.read_text(encoding="utf-8"), "{}")

    def test_displaced_file_of_version_0_1(self):
        with tempfile.TemporaryDirectory() as directory:
            old = Path(directory, "ask_popup.py")
            old.touch()
            path, saved = Path(directory, "settings.json"), Path(directory, "displaced.json")
            handler = self.command(f'python "{old.as_posix()}" stop')
            saved.write_text(json.dumps({"Stop": [{"hooks": [handler]}]}), encoding="utf-8")
            path.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "python",
                            "args": [str(manage_hooks.SCRIPT), "stop"]}]}]}}), encoding="utf-8")
            with patch.object(manage_hooks, "DISPLACED", saved):
                manage_hooks.update(path, install=False)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["hooks"]["Stop"], [{"hooks": [handler]}])


class AnswerCheckTests(unittest.TestCase):
    def test_matching_id_does_not_skip_the_content_check(self):
        asked = {"qid": "q", "created": 0, "mode": "questions", "keys": {"New?"}}
        for bad in ({"answers": {"Old?": "y"}}, {"answers": {}}, {"answers": {"New?": ""}}, {"answers": {"New?": 3}}, {}):
            with self.subTest(bad=bad):
                self.assertTrue(ask_popup.stale_reason({"qid": "q", **bad}, asked, 1))
        self.assertEqual(ask_popup.stale_reason({"qid": "q", "answers": {"New?": "y"}}, asked, 1), "")
        text = {"qid": "q", "created": 0, "mode": "text", "keys": set()}
        self.assertTrue(ask_popup.stale_reason({"qid": "q", "answer": ["no"]}, text, 1))


class LogTests(unittest.TestCase):
    def test_log_does_not_grow_without_end(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory, "log.txt")
            log.write_bytes(b"x" * 400_000)
            with patch.object(ask_popup, "LOG", str(log)):
                ask_popup.log("next")
            self.assertLess(log.stat().st_size, 1000)
            self.assertEqual(Path(str(log) + ".1").stat().st_size, 400_000)


class PreviewTests(unittest.TestCase):
    def test_a_second_preview_does_not_open(self):
        opened = []

        def window(spec, *args, **kwargs):
            opened.append(spec)
            if len(opened) == 1:
                plugin_bridge.preview({})  # The button pressed again while the window is open.
                self.assertTrue(Path(ask_config.LIVE, "preview.json").exists(), "the first preview's entry is gone")
            return {}

        with patch.object(ask_popup, "run_ui", window), patch.object(ask_popup, "mode", "plugin", create=True):
            plugin_bridge.preview({})
        self.assertEqual(len(opened), 1)


class OpenChatTests(unittest.TestCase):
    """The Orca CLI calls behind a row of the history and "Answer in the app"."""

    def open(self, cwd, *replies, sid="s1"):
        calls = []

        def run(command, **_):
            calls.append(command[1:-1])
            reply = replies[len(calls) - 1] if len(calls) <= len(replies) else {"ok": True}
            return subprocess.CompletedProcess(command, 0 if reply["ok"] else 1, json.dumps(reply).encode(), b"")

        with patch.multiple(ask_popup, create=True, mode="plugin", log=lambda _: None), \
                patch.object(ask_popup.subprocess, "run", run):
            return ask_popup.open_chat(sid, cwd), calls

    def test_bot_chat(self):
        self.assertEqual(self.open("C:\\Users\\me\\.orca\\bots\\nora"),
                         ("", [["bot", "chats", "open", "s1", "--bot", "nora", "--focus"]]))

    def test_workspace_chat_and_terminal(self):
        chat = {"ok": True, "result": {"places": [{"kind": "chat", "worktreeId": "w"}]}}
        self.assertEqual(self.open("C:\\work", chat)[1][1], ["worktree", "activate", "--worktree", "id:w"])
        terminal = {"ok": True, "result": {"places": [{"kind": "terminal", "handle": "t"}]}}
        self.assertEqual(self.open("C:\\work", terminal)[1][1], ["terminal", "switch", "--terminal", "t"])
        bots = {"ok": True, "result": {"places": [{"kind": "chat", "worktreeId": "folder:1", "workspace": "Iris"}]}}
        self.assertEqual(self.open("", bots)[1][1][:3], ["bot", "chats", "open"])

    def test_the_reason_is_returned(self):
        gone = {"ok": False, "error": {"message": "No agent s1"}}
        self.assertEqual(self.open("C:\\work", gone)[0], "No agent s1")

    def test_a_group_room_opens_from_the_orca_that_can(self):
        def status(version):
            return {"ok": True, "result": {"runtime": {"appVersion": version}}}
        member, notices = "bot-group-member-1a2b", [labels["room_open"] for labels in ask_config.LABELS.values()]
        opened = ["bot", "chats", "open", member, "--bot", "bot-id-1", "--focus"]
        with patch.object(ask_popup.orca_tab, "member_of",
                          lambda chat: ("room-1", "bot-id-1") if chat == member else None):
            for cwd in ("C:\\Users\\me\\.orca\\bots\\nora", "C:\\work", ""):  # Codex and Pi give none.
                for version in ("1.4.324", "1.4.1000", "1.5.0", "2.0.0-rc.1"):
                    with self.subTest(version=version, cwd=cwd):
                        self.assertEqual(self.open(cwd, status(version), sid=member), ("", [["status"], opened]))
                for old in (status("1.4.323"), status("1.3.999"), status(None), {"ok": True}, {"ok": False}):
                    with self.subTest(old=old, cwd=cwd):
                        why, calls = self.open(cwd, old, sid=member)
                        self.assertIn(why, notices)
                        self.assertEqual(calls, [["status"]])
            # A room that did not open is a failure in the panel, not a hint of where to answer.
            with patch.object(ask_popup, "opens_rooms", lambda: True), \
                    patch.object(ask_popup.subprocess, "run", side_effect=OSError("no orca")), \
                    patch.multiple(ask_popup, create=True, mode="plugin", log=lambda _: None):
                self.assertEqual(plugin_bridge.chat({"chat": member, "cwd": ""}), {"error": "no orca"})
        with patch.object(ask_popup.orca_tab, "member_of", lambda chat: None):  # The room is gone.
            why, calls = self.open("", status("1.4.324"), sid=member)
            self.assertIn(why, notices)
            self.assertEqual(calls, [])

    def test_a_group_room_member_chat_is_left_to_the_room(self):
        # An older Orca would open the bot's own chat in place of the room; the reason goes to the panel.
        member = "bot-group-member-1a2b"
        for language, reason in (("en", "Open the group room in Orca"), ("ko", "그룹 채팅에서 확인해 주세요")):
            with self.subTest(language=language), \
                    patch.object(ask_popup, "opens_rooms", lambda: False), \
                    patch.object(ask_config, "load", lambda: (ask_config.default_values() | {"LANGUAGE": language}, None)):
                for cwd in ("C:\\Users\\me\\.orca\\bots\\nora", "C:\\work", ""):
                    self.assertEqual(self.open(cwd, sid=member), (reason, []))
                    self.assertEqual(self.open(cwd, sid="orca_session_id:" + member), (reason, []))
                with patch.object(ask_popup.subprocess, "run", side_effect=AssertionError("ran the CLI")):
                    # Shown in the panel as where to answer, not as a failure.
                    self.assertEqual(plugin_bridge.chat({"chat": member, "cwd": "C:\\work"}), {"error": "", "notice": reason})

    def test_a_real_failure_reaches_the_panel_as_an_error(self):
        gone = {"ok": False, "error": {"message": "No agent s1"}}

        def run(command, **_):
            return subprocess.CompletedProcess(command, 1, json.dumps(gone).encode(), b"")
        with patch.multiple(ask_popup, create=True, mode="plugin", log=lambda _: None), \
                patch.object(ask_popup.subprocess, "run", run):
            self.assertEqual(plugin_bridge.chat({"chat": "s1", "cwd": "C:\\work"}), {"error": "No agent s1"})

    def test_a_closed_terminal_reaches_the_panel_in_plain_words(self):
        for language, closed in (("en", "The terminal that asked is closed, so it can't be opened."),
                                 ("ko", "질문한 터미널이 닫혀 있어 열 수 없습니다.")):
            for item, code, why in (({"terminal": "t"}, "terminal_exited", closed),
                                    ({"terminal": "t"}, "terminal_handle_stale", closed),
                                    ({"terminal": "t"}, "runtime_unavailable", "from the CLI"),  # Not closed.
                                    ({"chat": "s1"}, "terminal_exited", "from the CLI")):  # Not from "terminal switch".
                def run(command, **_):
                    reply = {"ok": False, "error": {"code": code, "message": "from the CLI"}}
                    return subprocess.CompletedProcess(command, 1, json.dumps(reply).encode(), b"")
                with self.subTest(language=language, item=item, code=code), \
                        patch.multiple(ask_popup, create=True, mode="plugin", log=lambda _: None), \
                        patch.object(ask_popup.subprocess, "run", run), \
                        patch.object(ask_config, "load", lambda: (ask_config.default_values() | {"LANGUAGE": language}, None)):
                    self.assertEqual(plugin_bridge.chat(item), {"error": why})



class SavedAnswerTests(unittest.TestCase):
    def test_only_a_saved_answer_that_is_still_there_opens(self):
        opened = []
        # Windows opens it with startfile, macOS with open, Linux with xdg-open.
        popen = lambda command, **_: opened.append(Path(command[-1]))
        with tempfile.TemporaryDirectory() as folder, patch.object(plugin_bridge.os, "startfile", opened.append, create=True), \
                patch.object(plugin_bridge.subprocess, "Popen", popen):
            saved, program = Path(folder, "draft_1.txt"), Path(folder, "a.exe")
            saved.write_text("x", encoding="utf-8")
            program.write_bytes(b"")
            self.assertEqual(plugin_bridge.draft({"draft": str(saved)}), {"error": ""})
            for gone in ({}, {"draft": ""}, {"draft": str(program)}, {"draft": str(Path(folder, "no.txt"))}):
                self.assertTrue(plugin_bridge.draft(gone)["error"])
        self.assertEqual(opened, [saved])



class SkipWordTests(unittest.TestCase):
    def test_words_match_without_case(self):
        self.assertTrue(ask_popup_question.has_word("다른 채팅에서 답해 주세요.", ["다른 채팅"]))
        self.assertTrue(ask_popup_question.has_word("Push to MAIN?", ["main"]))
        self.assertFalse(ask_popup_question.has_word("배포할까요?", ["다른 채팅"]))

    def test_the_switch_and_the_words_are_saved_together(self):
        import ask_settings
        with patch.object(ask_config, "load", return_value=(ask_config.default_values() | {"SKIP_WORDS": ["a"], "SKIP_WORDS_ON": True}, None)):
            raw = ask_settings.to_form(ask_config.default_values())
            for key in ("WAIT_SEC", "IDLE_SKIP", "AWAY_SEC"):
                raw[key + "_unit"] = "s"
            kept = ask_settings.from_form({k: v for k, v in raw.items() if not k.startswith("SKIP_WORDS")}, "en")
            self.assertEqual((kept["SKIP_WORDS_ON"], kept["SKIP_WORDS"]), (True, ["a"]))  # The old window keeps them.
            given = ask_settings.from_form(raw | {"SKIP_WORDS": " 다른 채팅 \nMain\nmain\n", "SKIP_WORDS_ON": False}, "en")
            self.assertEqual((given["SKIP_WORDS_ON"], given["SKIP_WORDS"]), (False, ["다른 채팅", "Main"]))


class KoreanTextTests(unittest.TestCase):
    """Texts a macOS or Linux person sees in the settings window, and errors with the language set to Korean."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="ask_ko_"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        local = self.folder / "ask-popup.local.json"
        local.write_text('{"LANGUAGE": "ko"}', encoding="utf-8")
        started = patch.object(ask_config, "LOCAL", local)
        started.start()
        self.addCleanup(started.stop)
        self.settings = self.folder / "settings.json"

    def test_settings_window_names_no_windows_parts_on_macos_and_linux(self):
        config = ask_config.load()[0]
        values = ask_settings.to_form(config)
        for language, windows_line in (("en", "Popup window: Windows Forms (WebView2 not found)"),
                                       ("ko", "팝업 화면: Windows Forms(WebView2를 찾지 못했습니다)")):
            for platform in ("darwin", "linux", "win32"):
                with self.subTest(language=language, platform=platform), patch.object(sys, "platform", platform), \
                        patch.object(ask_settings, "visible_apps", return_value=[]), \
                        patch.object(ask_popup, "UI_WV", str(self.folder / "none")):
                    line = ask_popup.settings_spec(values, language, self.settings)["form"]["webview"]
                    if platform == "win32":
                        self.assertEqual(line, windows_line)
                    else:
                        self.assertNotIn("Windows", line)
                        self.assertNotIn("WebView2", line)
                        self.assertIn("WebKit", line)

    def test_a_wrong_value_in_a_korean_file_leaves_the_windows_korean(self):
        def strings(value):
            if isinstance(value, str):
                yield value
            for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
                yield from strings(item)

        tables = lambda code: set(strings([ask_config.LABELS[code], ask_settings.TEXT[code]]))
        english = tables("en") - tables("ko")
        for wrong in ('"WAIT_SEC": 9999', '"NOPE": 1', '"ATTACH_DIR": " "'):
            with self.subTest(wrong=wrong), patch.object(ask_settings, "visible_apps", return_value=[]):
                ask_config.LOCAL.write_text('{"LANGUAGE": "ko", %s}' % wrong, encoding="utf-8")
                config, error = ask_config.load()
                shown = []
                with patch.object(ask_popup, "config", config, create=True), \
                        patch.object(ask_popup, "run_ui", side_effect=lambda spec: shown.append(spec)):
                    ask_popup.edit_settings(error, self.settings)
                    ask_popup.tell("who", "#000000", ask_config.LABELS[config["LANGUAGE"]]["terminal_closed"])
                shown.append(ask_popup.popup_spec(config, {"mode": "questions", "questions": []}, "who", "#000000"))
                texts = list(strings(shown))
                self.assertEqual([text for text in texts if text in english and text != "English"], [])
                notice = shown[0]["form"]["notice"]["text"]
                self.assertEqual(notice, ask_settings.TEXT["ko"]["err_load"].format(error=error))
                self.assertKorean(error)

    def test_hook_errors_are_in_the_language_of_the_window(self):
        self.settings.write_text('{"hooks": []}', encoding="utf-8")
        for saved, window in (("ko", "en"), ("en", "ko")):
            with self.subTest(window=window):
                ask_config.LOCAL.write_text('{"LANGUAGE": "%s"}' % saved, encoding="utf-8")
                kind, message, _ = ask_settings.change_hooks(self.settings, True, window)
                self.assertEqual((kind, message), ("error", ask_settings.TEXT[window]["hook_failed"].format(
                    error=ask_config.error_text("hooks_object", window))))

    def test_a_record_that_cannot_be_read_at_disconnect_is_worded(self):
        denied = PermissionError(13, "Permission denied")
        with patch.object(manage_hooks, "load_displaced", side_effect=denied), \
                patch.object(plugin_bridge, "claude_settings", return_value=self.settings):
            self.assertKorean(self.raised(lambda: plugin_bridge.uninstall({})))
            ask_config.LOCAL.write_text('{"LANGUAGE": "en"}', encoding="utf-8")
            self.assertEqual(self.raised(lambda: plugin_bridge.uninstall({})), str(denied))

    def assertKorean(self, text):
        self.assertRegex(text, "[가-힣]")

    def raised(self, call):
        with self.assertRaises((OSError, ValueError)) as failed:
            call()
        return str(failed.exception)

    def test_hook_and_opencode_errors(self):
        for hooks in ([], {"Stop": {}}, {"Stop": [1]}, {"Stop": [{"hooks": [1]}]}):
            with self.subTest(hooks=hooks):
                self.assertKorean(self.raised(lambda: manage_hooks.merge({"hooks": hooks}, True)))
        self.settings.write_text("[]", encoding="utf-8")
        self.assertKorean(self.raised(lambda: manage_hooks.change(self.settings, True)))
        with patch.object(Path, "read_bytes", side_effect=[b"{}", b'{"a": 1}']), \
                patch.object(manage_hooks, "load_displaced", return_value=[]):
            self.assertKorean(self.raised(lambda: manage_hooks.change(self.settings, True)))
        other = self.folder / "plugin.js"
        other.write_text("someone else's", encoding="utf-8")
        with patch.object(opencode, "target", return_value=other):
            self.assertKorean(self.raised(opencode.install))

    def test_setting_errors(self):
        defaults = ask_config.default_values()
        for values in ([], {"NOPE": 1}, {"SKIP_CWD": [""]}, {"WAIT_SEC": 1501}, {"ATTACH_DIR": " "},
                       {"LANGUAGE": "fr"}):
            if isinstance(values, dict):
                values = {"LANGUAGE": "ko"} | values
            with self.subTest(values=values):
                with patch.object(ask_config, "default_values", return_value=defaults | {"LANGUAGE": "ko"}):
                    self.assertKorean(self.raised(
                        lambda: ask_config.validate(values, defaults | {"LANGUAGE": "ko"})))

    def test_open_chat_errors(self):
        def answer(code, out):
            return subprocess.CompletedProcess([], code, out, b"")

        for platform in ("darwin", "linux"):
            for name, sid, run in (
                    ("no chat", "", {"return_value": answer(0, b"{}")}),
                    ("gone", "abc", {"return_value": answer(0, b'{"ok": true, "result": {"places": []}}')}),
                    ("exit", "abc", {"return_value": answer(1, b"")}),
                    ("slow", "abc", {"side_effect": subprocess.TimeoutExpired("orca", 15)})):
                with self.subTest(platform=platform, name=name), patch.object(sys, "platform", platform), \
                        patch.object(subprocess, "run", **run), patch.object(ask_popup, "log"), \
                        patch.object(ask_popup, "mode", "plugin", create=True):
                    self.assertKorean(ask_popup.open_chat(sid, "/tmp/work"))

    def test_panel_hook_errors(self):
        self.settings.write_text("{broken", encoding="utf-8")
        with patch.object(plugin_bridge, "claude_settings", return_value=self.settings):
            self.assertKorean(plugin_bridge.hooks({})["error"])
            for action in (plugin_bridge.install, plugin_bridge.uninstall):
                self.assertKorean(self.raised(lambda: action({})))


class SkipFolderTests(unittest.TestCase):
    def test_full_paths_skip_the_folder_and_below_and_parts_match_anywhere(self):
        if os.name == "nt":
            cases = [("C:/work/gallery/sub", ["C:/work/gallery"], True), ("C:/work/gallery_backup", ["C:/work/gallery"], False),
                     ("C:/work/gallery/sub", ["C:\\work\\gallery"], True), ("C:\\Work\\Gallery", ["c:/work/gallery/"], True),
                     ("C:/w/scratch-1", ["scratch"], True), ("\\\\nas\\shared", ["\\\\nas\\share"], False), ("", ["C:/x"], False)]
        else:  # Paths are case-sensitive here and full paths start with /.
            cases = [("/work/gallery/sub", ["/work/gallery"], True), ("/work/gallery_backup", ["/work/gallery"], False),
                     ("/work/gallery", ["/work/gallery/"], True), ("/Work/Gallery", ["/work/gallery"], False),
                     ("/w/scratch-1", ["scratch"], True), ("", ["/x"], False)]
        for cwd, entries, skipped in cases:
            self.assertEqual(ask_popup.skipped_folder(cwd, entries), skipped, (cwd, entries))

class NoXWaylandNoticeTests(unittest.TestCase):
    """Without XWayland the hook tells once after each plugin start, per installed copy."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ask_noxw_")
        self.addCleanup(self.tmp.cleanup)
        for name, value in (("no_x11", "xwayland"), ("x11_lost", False), ("config", {"LANGUAGE": "en"})):
            patcher = patch.object(ask_popup, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def copy(self, name):
        return patch.object(ask_config, "LIVE", Path(self.tmp.name, name, "live"))

    def test_once_until_the_plugin_starts_again(self):
        with self.copy("a"):
            self.assertIn("XWayland", ask_popup.no_x11_notice())
            self.assertEqual(ask_popup.no_x11_notice(), "")
            (ask_config.LIVE / ask_popup.NO_X11_MARK).unlink()  # What the plugin does when it starts.
            self.assertIn("XWayland", ask_popup.no_x11_notice())
            self.assertIn("XWayland", ask_popup.no_x11_notice(once=False))

    def test_questions_at_the_same_moment_tell_once(self):
        start, told = threading.Barrier(12), []
        def ask():
            start.wait()
            told.append(ask_popup.no_x11_notice())
        with self.copy("a"):
            threads = [threading.Thread(target=ask) for _ in range(12)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(sum(bool(text) for text in told), 1)

    def test_no_screen_at_all_says_so_not_xwayland(self):
        with self.copy("a"), patch.object(ask_popup, "no_x11", "display"):
            text = ask_popup.no_x11_notice(once=False)
        self.assertIn("DISPLAY", text)
        self.assertNotIn("XWayland", text)

    def test_screen_state_is_written_for_the_panel(self):
        with self.copy("a"):
            for state in ("xwayland", "ok", "display"):
                ask_popup.note_screen(state)
                self.assertEqual((ask_config.LIVE / ask_popup.SCREEN_STATE).read_text(encoding="utf-8"), state)
            self.assertEqual([p.name for p in ask_config.LIVE.iterdir() if p.name.endswith(".tmp")], [])
            # The notice mark is separate: a popup that showed does not reset "told once".
            self.assertIn("XWayland", ask_popup.no_x11_notice())
            ask_popup.note_screen("ok")
            self.assertTrue((ask_config.LIVE / ask_popup.NO_X11_MARK).exists())

    def test_told_again_when_xwayland_goes_away_after_popups_showed(self):
        with self.copy("a"):
            ask_popup.screen_after("xwayland")  # Missing from the start: install it.
            self.assertIn("Install XWayland", ask_popup.no_x11_notice())
            ask_popup.note_screen("ok")  # XWayland came back and a popup's page showed (ask_popup_gtk.py writes this).
            ask_popup.screen_after("")
            self.assertFalse((ask_config.LIVE / ask_popup.NO_X11_MARK).exists())
            ask_popup.screen_after("xwayland")  # Then it went away again.
            self.assertEqual(ask_popup.x11_lost, True)
            text = ask_popup.no_x11_notice()
            self.assertIn("isn't responding", text)
            self.assertIn("restart the computer", text)
            self.assertNotIn("Install", text)
            ask_popup.screen_after("xwayland")  # Still gone: not told on every question.
            self.assertEqual(ask_popup.x11_lost, False)
            self.assertEqual(ask_popup.no_x11_notice(), "")

    def test_a_window_that_never_showed_does_not_tell_again(self):
        with self.copy("a"):
            ask_popup.screen_after("xwayland")
            self.assertTrue(ask_popup.no_x11_notice())
            ask_popup.screen_after("")  # Ended without its page showing: the state still says "xwayland".
            self.assertTrue((ask_config.LIVE / ask_popup.NO_X11_MARK).exists())
            self.assertEqual(ask_popup.no_x11_notice(), "")

    def test_stopped_responding_in_korean_and_no_screen_wins(self):
        with self.copy("a"), patch.object(ask_popup, "x11_lost", True):
            with patch.object(ask_popup, "config", {"LANGUAGE": "ko"}):
                self.assertIn("응답하지 않아", ask_popup.no_x11_notice(once=False))
            with patch.object(ask_popup, "no_x11", "display"):
                self.assertIn("DISPLAY", ask_popup.no_x11_notice(once=False))

    def test_screen_refusal_maps_each_message(self):
        xw = "ask_popup_gtk: needs XWayland: this Wayland session has no X11"
        no = "ask_popup_gtk: DISPLAY and WAYLAND_DISPLAY are missing"
        self.assertEqual(ask_popup.screen_refusal(3, xw), "xwayland")
        self.assertEqual(ask_popup.screen_refusal(3, no), "display")
        self.assertEqual(ask_popup.screen_refusal(1, xw), "")
        self.assertEqual(ask_popup.screen_refusal(3, "Gtk-WARNING: something else"), "")
        # DISPLAY set but nothing answering: XWayland gone under Wayland; on a plain X11 desktop it stays unnamed.
        gone = "Ask Me GTK unavailable: GTK cannot open the display (X11/Wayland)"
        self.assertEqual(ask_popup.screen_refusal(3, gone, {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}), "xwayland")
        self.assertEqual(ask_popup.screen_refusal(3, gone, {"DISPLAY": ":0"}), "")

    @unittest.skipUnless(sys.platform == "linux", "the Linux window path of run_ui")
    def test_run_ui_tells_again_when_the_window_cannot_reach_xwayland_any_more(self):
        fake = Path(self.tmp.name, "app")
        fake.mkdir()
        shown = fake / "ask_popup_gtk.py"
        shown.write_text("import json, sys\nspec = json.load(open(sys.argv[1]))\n"
                         "open(spec['screen_state'], 'w').write('ok')\n", encoding="utf-8")
        gone = fake / "gone.py"
        gone.write_text("import sys\nprint('Ask Me GTK unavailable: GTK cannot open the display (X11/Wayland)', "
                        "file=sys.stderr)\nsys.exit(3)\n", encoding="utf-8")
        spec = {"wait_sec": 5, "mode": "text", "text": "q"}
        env = {**os.environ, "DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}
        with self.copy("a"), patch.object(ask_popup, "HERE", str(fake)), \
                patch.object(ask_popup, "mode", "pre", create=True), patch.dict(os.environ, env, clear=True):
            mark = ask_config.LIVE / ask_popup.NO_X11_MARK
            ask_config.LIVE.mkdir(parents=True)
            mark.touch()  # Told once already, earlier.
            ask_popup.run_ui(spec)  # The page showed.
            self.assertFalse(mark.exists())
            shown.write_text(gone.read_text(encoding="utf-8"), encoding="utf-8")
            ask_popup.run_ui(spec)  # XWayland gone.
            self.assertEqual((ask_popup.no_x11, ask_popup.x11_lost), ("xwayland", True))
            self.assertIn("isn't responding", ask_popup.no_x11_notice())
            ask_popup.run_ui(spec)  # Still gone: quiet.
            self.assertEqual(ask_popup.no_x11_notice(), "")

    def test_hook_matches_the_window_s_own_refusal_messages(self):
        # run_ui tells the two refusals apart by these words in ask_popup_gtk.py's stderr.
        source = (Path(ask_popup.__file__).parent / "ask_popup_gtk.py").read_text(encoding="utf-8")
        hook = Path(ask_popup.__file__).read_text(encoding="utf-8")
        for words in ("needs XWayland", "WAYLAND_DISPLAY are missing", "GTK cannot open the display"):
            self.assertIn(words, source)
            self.assertIn(f'"{words}" in err', hook)

    def test_each_installed_copy_tells_its_own_first_time(self):
        for name in ("a", "b"):
            with self.copy(name):
                self.assertIn("XWayland", ask_popup.no_x11_notice(), name)


class PopupPageTests(unittest.TestCase):
    def test_the_page_knows_when_the_popup_closes(self):
        config = ask_config.default_values() | {"AWAY_SEC": 90}
        questions = {"mode": "questions", "questions": [{"question": "Q?", "options": [{"label": "A"}]}]}
        with patch.object(ask_popup, "away_supported", return_value=True):
            self.assertIn('"away_sec": 90', ask_popup.ui_page(ask_popup.popup_spec(config, questions, "a", "#fff")))
            self.assertIn('"away_sec": 0', ask_popup.ui_page(ask_popup.popup_spec(config, questions, "a", "#fff", away=False)))
        # Where the popup can't tell you're away (XWayland), it neither closes for it nor says it will.
        with patch.object(ask_popup, "away_supported", return_value=False):
            self.assertIn('"away_sec": 0', ask_popup.ui_page(ask_popup.popup_spec(config, questions, "a", "#fff")))

    def test_away_is_always_supported_off_linux(self):
        for platform in ("win32", "darwin"):
            with patch.object(ask_popup.sys, "platform", platform):
                self.assertTrue(ask_popup.away_supported())

    def test_both_languages_have_the_same_labels(self):
        self.assertEqual(ask_config.LABELS["en"].keys(), ask_config.LABELS["ko"].keys())

# The interpreter binary itself: on macOS /usr/bin/python3 is a launcher that execs another file, so a child
# started from sys.executable changes its program path a moment after it starts.
PYTHON = (lifecycle.program_of(os.getpid()) if lifecycle else "") or sys.executable


@unittest.skipUnless(lifecycle, "lifecycle module missing")
class LifecycleTests(unittest.TestCase):
    def setUp(self):
        lifecycle.DISABLED.unlink(missing_ok=True)
        self.orca = subprocess.Popen([PYTHON, "-c", "import time; time.sleep(60)"])
        self.exe = lifecycle.program_of(self.orca.pid)
        self.real_plugin_on = lifecycle.plugin_on
        self.says = None  # What the Orca CLI would answer; None: it can't be asked.
        lifecycle.plugin_on = lambda info: self.says

    def tearDown(self):
        lifecycle.plugin_on = self.real_plugin_on
        self.orca.kill()
        self.orca.wait()
        lifecycle.ALIVE.unlink(missing_ok=True)
        lifecycle.DISABLED.unlink(missing_ok=True)

    def beat(self, age=0):
        lifecycle.ALIVE.write_text(json.dumps({"pid": self.orca.pid, "exe": self.exe}), encoding="utf-8")
        os.utime(lifecycle.ALIVE, (time.time() - age,) * 2)

    def test_worker_gone_while_orca_runs_turns_the_hooks_off(self):
        self.beat()
        self.assertTrue(lifecycle.watch(grace=0.6, step=0.1))
        self.assertTrue(lifecycle.inactive())

    def test_orca_quitting_or_a_new_worker_does_not(self):
        self.beat()
        self.orca.kill()
        self.orca.wait()
        self.assertFalse(lifecycle.watch(grace=2, step=0.1))
        self.assertFalse(lifecycle.inactive())
        self.orca = subprocess.Popen([PYTHON, "-c", "import time; time.sleep(60)"])
        self.beat(age=30)
        import threading
        later = threading.Timer(0.3, self.beat)
        later.start()
        self.assertFalse(lifecycle.watch(grace=3, step=0.1))
        later.join()

    def test_a_worker_that_starts_while_orca_is_asked_keeps_the_hooks_on(self):
        def asked(info):
            self.beat()  # The new worker's first sign of life.
            return False
        self.beat(age=5)
        lifecycle.plugin_on = asked
        self.assertFalse(lifecycle.watch(grace=0.3, step=0.1))
        self.beat(age=lifecycle.STALE_SEC + 10)
        self.assertFalse(lifecycle.inactive())
        self.assertFalse(lifecycle.DISABLED.exists())

    def test_restart_leaves_the_plugin_on_without_a_worker(self):
        self.beat(age=120)
        self.says = True  # Idle: enabled, its worker not started yet.
        self.assertFalse(lifecycle.watch(grace=0.6, step=0.1, ask_every=0.2))
        self.assertFalse(lifecycle.inactive())
        self.assertFalse(lifecycle.DISABLED.exists())

    def test_orca_reopened_with_the_plugin_off(self):
        """Disabled and quit before watch() could see it: the next run of Orca still says it is off."""
        self.beat(age=3600)
        self.orca.kill()
        self.orca.wait()
        self.assertFalse(lifecycle.inactive())  # Orca closed: popups keep working.
        self.says = False  # Orca is open again, another process, and reports the plugin disabled.
        self.assertTrue(lifecycle.inactive())

    def test_closed_orca_is_not_asked(self):
        self.orca.kill()
        self.orca.wait()
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "orca-runtime.json").write_text(json.dumps({"pid": self.orca.pid}))
            self.assertFalse(lifecycle.may_answer({"profile": directory}))
            Path(directory, "orca-runtime.json").write_text(json.dumps({"pid": os.getpid()}))
            self.assertTrue(lifecycle.may_answer({"profile": directory}))
        self.assertTrue(lifecycle.may_answer({}))

    def test_disabled_is_marked_without_waiting_out_the_margin(self):
        self.beat()
        self.says = False
        started = time.monotonic()
        self.assertTrue(lifecycle.watch(grace=30, step=0.1, ask_every=0.2))
        self.assertLess(time.monotonic() - started, 5)

    def test_plugin_state_is_read_from_the_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            # The CLI next to the app, where bundled_clis() looks on each OS, answering with list.json.
            if WINDOWS:
                info = {"exe": str(Path(directory, "Orca.exe"))}
            elif sys.platform == "darwin":
                info = {"exe": str(Path(directory, "Orca.app", "Contents", "MacOS", "Orca"))}
            else:
                info = {"exe": str(Path(directory, "orca"))}
            cli = lifecycle.bundled_clis(info["exe"])[0]
            cli.parent.mkdir(parents=True)
            if WINDOWS:
                cli.write_text('@type "%~dp0list.json"\r\n')
            else:
                cli.write_text('#!/bin/sh\ncat "$(dirname "$0")/list.json"\n')
                cli.chmod(0o755)
            for status, expected in (("idle", True), ("running", True), ("disabled", False), ("pending", False),
                                     (None, False)):
                plugins = [{"pluginKey": "a.other", "status": "running"}]
                if status:
                    plugins.append({"pluginKey": "local.ask-popup", "status": status})
                (cli.parent / "list.json").write_text(json.dumps({"ok": True, "result": {"plugins": plugins}}))
                with self.subTest(status=status):
                    self.assertIs(self.real_plugin_on(info), expected)
            (cli.parent / "list.json").write_text("not json")
            self.assertIsNone(self.real_plugin_on(info))

    @unittest.skipUnless(WINDOWS, "Windows junction")
    def test_orca_reached_through_a_link_is_still_running(self):
        """The worker may name Orca by a junction or symlink; Windows names the file it points to."""
        with tempfile.TemporaryDirectory() as directory:
            real, link = Path(directory, "real"), Path(directory, "link")
            real.mkdir()
            shutil.copy(Path(os.environ["SystemRoot"], "System32", "ping.exe"), real / "app.exe")
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], check=True, capture_output=True)
            process = subprocess.Popen([str(link / "app.exe"), "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL)
            try:
                self.assertTrue(lifecycle.orca_running({"pid": process.pid, "exe": str(link / "app.exe")}))
                self.assertFalse(lifecycle.orca_running({"pid": process.pid, "exe": str(real / "other.exe")}))
            finally:
                process.kill()
                process.wait()
                os.rmdir(link)

    @unittest.skipIf(WINDOWS, "POSIX symlink")
    def test_orca_reached_through_a_symlink_is_still_running(self):
        """On Linux and macOS the worker may name Orca through a symlink to the real program."""
        with tempfile.TemporaryDirectory() as directory:
            real = Path(PYTHON)
            link = Path(directory, "orca-link")
            link.symlink_to(real)
            process = subprocess.Popen([str(link), "-c", "import time; time.sleep(60)"])
            try:
                self.assertTrue(lifecycle.orca_running({"pid": process.pid, "exe": str(link)}))
                self.assertFalse(lifecycle.orca_running({"pid": process.pid, "exe": str(Path(directory, "other"))}))
            finally:
                process.kill()
                process.wait()

    def test_stale_heartbeat_with_orca_running(self):
        self.assertFalse(lifecycle.inactive())  # No plugin at all.
        self.beat(age=30)
        self.assertFalse(lifecycle.inactive())  # Starting, updating, just woken: within the margin.
        self.beat(age=120)
        self.assertTrue(lifecycle.inactive())
        self.orca.kill()
        self.orca.wait()
        self.assertTrue(lifecycle.inactive())  # Stays off after Orca quits.


class OtherAgentTests(unittest.TestCase):
    """Mode "ask": questions from agents other than Claude Code."""

    QS = [{"question": "Where?", "options": [{"label": "A"}, {"label": "B, then C"}], "multiSelect": True},
          {"question": "Why?", "options": []}]

    def fallback(self, spec):
        with tempfile.TemporaryDirectory() as directory:
            path, out = Path(directory, "spec.json"), Path(directory, "out.json")
            probe = Path(directory, "probe.png")
            probe.write_bytes(b"probe")
            spec["_test"]["probe"] = str(probe)
            spec["attach_dir"] = directory
            path.write_text(json.dumps(ask_popup.ui_spec(spec)), encoding="utf-8")
            result = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                                     "-WindowStyle", "Hidden", "-File", ask_popup.UI, str(path), str(out)],
                                    capture_output=True, timeout=25, creationflags=ask_popup.NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            return json.loads(out.read_text(encoding="utf-8"))

    def ask(self, window, **given):
        shown = []

        def run_ui(spec, session=None, live_id=None):
            shown.append(spec)
            return window
        given = {"session_id": "ask-" + uuid4().hex, "agent": "OpenCode", "cwd": "", "questions": self.QS, **given}
        out = io.StringIO()
        with patch.object(ask_popup, "run_ui", run_ui), patch.object(ask_popup, "front_exe", lambda: ""), \
             patch.object(ask_popup, "idle_sec", lambda: 0), patch.object(sys, "argv", ["ask_popup.py", "ask"]), \
             patch.object(ask_popup.ask_config, "load", lambda: (ask_config.default_values(), None)), \
             patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(given).encode()))), redirect_stdout(out):
            self.assertEqual(ask_popup.main(), 0)
        return shown, json.loads(out.getvalue()) if out.getvalue() else None

    def test_answers_go_back_as_lists(self):
        window = {"answers": {"0": "A, B, then C", "1": "Because"}, "picked": {"0": ["A", "B, then C"], "1": []}}
        shown, out = self.ask(window, reply=True)
        self.assertFalse(shown[0]["view"])
        self.assertEqual(out, {"answers": [["A", "B, then C"], ["Because"]]})
        window["answers"]["0"] = "A, B, then C (note: soon)"
        self.assertEqual(self.ask(window, reply=True)[1]["answers"][0], ["A, B, then C (note: soon)"])
        window = {"answers": {"0": "A", "1": "x"}, "picked": {"0": "A", "1": None}}  # One-item lists arrive bare.
        self.assertEqual(self.ask(window, reply=True)[1]["answers"][0], ["A"])

    def test_without_reply_it_only_shows_and_leads_to_the_chat(self):
        opened = []
        with patch.object(ask_popup, "open_chat", lambda *a: opened.append(a) or ""):
            shown, out = self.ask({"skip": True}, chat="c1", terminal="t1", who="my-app")
        self.assertIsNone(out)
        self.assertTrue(shown[0]["view"])
        self.assertEqual(shown[0]["labels"]["skip"], "Go to the chat")
        self.assertEqual(shown[0]["labels"]["question"], "Answer in the chat")
        self.assertEqual((shown[0]["who"], shown[0]["agent"]), ("my-app", "OpenCode"))
        self.assertIsNone(self.ask({"answers": {"Where?": "A"}})[1])  # Never an answer from a popup that only shows.

    def test_equal_questions_have_separate_answers(self):
        shown, out = self.ask({"answers": {"0": "first", "1": "second"}}, reply=True,
                              questions=[self.QS[1], self.QS[1]])
        self.assertFalse(shown[0]["view"])
        self.assertEqual(out, {"answers": [["first"], ["second"]]})

    @unittest.skipUnless(WINDOWS and os.environ.get("ASK_POPUP_HEADLESS") != "1", "Windows fallback GUI")
    def test_fallback_view_has_no_editable_options_or_memo(self):
        spec = ask_popup.popup_spec(ask_config.default_values(),
                                    {"mode": "questions", "questions": self.QS, "view": True}, "my-app", "#fff")
        spec["_test"] = {"eval": (
            "$n = 0; foreach ($g in $main.Controls) { foreach ($c in $g.Controls) { "
            "if ($c -is [System.Windows.Forms.CheckBox] -or $c -is [System.Windows.Forms.RadioButton] "
            "-or $c -is [PadBox]) { $n++ } } }; "
            "[void](Add-Files @([string]$spec._test.probe)); "
            "$script:result = @{ editable = $n; attached = $script:atts.Count }; $form.Close()"
        )}
        self.assertEqual(self.fallback(spec), {"editable": 0, "attached": 0})

    @unittest.skipUnless(WINDOWS and os.environ.get("ASK_POPUP_HEADLESS") != "1", "Windows fallback GUI")
    def test_fallback_indexed_questions_return_separate_answers(self):
        questions = [{"question": "Same?", "options": [{"label": "A"}, {"label": "B"}]},
                     {"question": "Same?", "options": [{"label": "A"}, {"label": "B"}]}]
        spec = ask_popup.popup_spec(ask_config.default_values(),
                                    {"mode": "questions", "questions": questions, "indexed": True}, "my-app", "#fff")
        spec["_test"] = {"eval": (
            "$items[0][1][0].Checked = $true; $items[1][1][1].Checked = $true; "
            "$script:result = & $collect; $form.Close()"
        )}
        self.assertEqual(self.fallback(spec)["answers"], {"0": "A", "1": "B"})

    def test_nothing_to_ask(self):
        for questions in ([], None, [{"question": " "}], ["x"]):
            self.assertEqual(self.ask({}, questions=questions), ([], None))

    def test_the_page_has_nothing_to_fill_in(self):
        spec = ask_popup.popup_spec(ask_config.default_values(), {"mode": "questions", "questions": self.QS, "agent": "Codex", "view": True}, "my-app", "#fff")
        page = ask_popup.ui_page(spec)
        self.assertIn('"view": true', page)
        self.assertIn('"agent": "Codex"', page)


class GroupRoomTests(unittest.TestCase):
    """A bot group room's member chat (bot-group-member-...): Orca doesn't yet post a reply typed in a popup to the
    room, so a spoken question only points there; a choice question is answered in the same turn and stays as it was."""
    MEMBER = "bot-group-member-1a2b"
    STOP = {"hook_event_name": "Stop", "last_assistant_message": "Should I keep the old file?"}
    PRE = {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion",
           "tool_input": {"questions": [{"question": "Keep the old file?", "options": [{"label": "Yes"}, {"label": "No"}]}]}}

    def hook(self, mode, data, window, chat, language="en", focus=None):
        shown, board = [], []

        def run_ui(spec, session=None, live_id=None):
            shown.append(spec)
            return window
        config = ask_config.default_values() | {"LANGUAGE": language} | ({} if focus is None else {"FOCUS_APP": focus})
        given = {"session_id": "room-" + uuid4().hex, "cwd": "", **data}
        out, err = io.StringIO(), io.StringIO()
        with patch.object(ask_popup, "run_ui", run_ui), patch.object(ask_popup, "front_exe", lambda: ""), \
                patch.object(ask_popup, "idle_sec", lambda: 0), patch.object(sys, "argv", ["ask_popup.py", mode]), \
                patch.object(ask_popup.ask_config, "load", lambda: (config, None)), \
                patch.object(ask_popup, "board_put", lambda spec, answerable: board.append(answerable)), \
                patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": chat}), \
                patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(given).encode()))), \
                redirect_stdout(out), redirect_stderr(err):
            code = ask_popup.main()
        return code, shown, board, out.getvalue(), err.getvalue()

    def test_a_spoken_question_only_points_to_the_room(self):
        for language, room, button in (("en", "Answer this one in the group room", "Open Orca"),
                                       ("ko", "이 질문은 그룹 채팅에서 답해 주세요", "Orca 열기")):
            with self.subTest(language=language):
                code, shown, board, out, err = self.hook("stop", self.STOP, {"skip": True}, self.MEMBER, language)
                self.assertEqual((code, out, err), (0, "", ""))  # The Stop hook ends with no answer.
                self.assertTrue(shown[0]["view"])
                self.assertEqual(shown[0]["labels"]["question"], room)
                self.assertEqual(shown[0]["labels"]["skip"], button)  # The room can't be opened: only Orca comes forward.
                self.assertEqual(board, [False])  # On the board as a question it can't answer.
                self.assertIn('"view": true', ask_popup.ui_page(shown[0]))

    def test_open_orca_brings_orca_forward_whatever_the_app_to_bring_forward(self):
        for focus in ("Code", "", "Orca"):
            with self.subTest(focus=focus):
                _, shown, _, _, _ = self.hook("stop", self.STOP, {"skip": True}, self.MEMBER, focus=focus)
                self.assertEqual(shown[0]["focus_app"], "Orca")  # Each window raises it by Orca's own name.
        _, shown, _, _, _ = self.hook("stop", self.STOP, {"answer": "Keep it"}, "chat-a", focus="Code")
        self.assertEqual(shown[0]["focus_app"], "Code")  # Other questions go by the setting as before.

    def test_a_choice_question_from_the_room_is_still_answered_in_the_popup(self):
        code, shown, board, out, _ = self.hook("pre", self.PRE, {"answers": {"Keep the old file?": "Yes"}}, self.MEMBER)
        self.assertEqual(code, 0)
        self.assertFalse(shown[0].get("view"))
        self.assertEqual(board, [True])
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["updatedInput"]["answers"], {"Keep the old file?": "Yes"})

    def test_other_chats_answer_a_spoken_question_as_before(self):
        for chat in ("chat-a", "orca_session_id:chat-a", ""):
            with self.subTest(chat=chat):
                code, shown, board, _, err = self.hook("stop", self.STOP, {"answer": "Keep it"}, chat)
                self.assertEqual(code, 2)
                self.assertFalse(shown[0].get("view"))
                self.assertEqual(shown[0]["labels"]["question"], "Question")
                self.assertEqual(board, [True])
                self.assertIn("Keep it", err)


class OpenCodeFileTests(unittest.TestCase):
    def test_add_update_and_remove(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"ASK_POPUP_OPENCODE": folder}):
            self.assertEqual(opencode.status()["on"], False)
            opencode.install()
            path = Path(folder, "plugins", "ask-me.js")
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("__PYTHON__", text)
            self.assertNotIn("__APP__", text)
            path.write_text(opencode.MARK + " old", encoding="utf-8")
            opencode.refresh()
            self.assertEqual(path.read_text(encoding="utf-8"), text)
            opencode.uninstall()
            self.assertFalse(path.exists())
            opencode.refresh()  # Not connected: nothing is added.
            self.assertFalse(path.exists())
            path.write_text("someone else's", encoding="utf-8")
            self.assertRaises(OSError, opencode.install)
            opencode.uninstall()
            self.assertTrue(path.exists())


if __name__ == "__main__":
    unittest.main()
