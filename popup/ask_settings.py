"""Settings window data: field texts, form conversion and hook status for ask_ui.html."""

from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import ask_config
import manage_hooks

OFF = ask_config.HERE / "ask_popup.off"
LISTS = ("SKIP_FRONT", "SKIP_CWD")
NUMBERS = ("WAIT_SEC", "IDLE_SKIP", "AWAY_SEC")
SWITCHES = ("IDLE_SKIP", "AWAY_SEC")   # 0 in the file means off; the window shows a checkbox instead.
MAX_SEC = 1500
BAD_NAME = re.compile(r'[<>"|?*\x00-\x1f]')

TEXT = {
    "ko": {
        "title": "Ask Me 설정",
        "state_all": "훅이 Claude Code에 등록돼 있습니다",
        "state_none": "아직 훅이 Claude Code에 등록되지 않았습니다",
        "state_none_help": "훅을 설치하면 Claude Code가 질문할 때 팝업이 뜹니다.",
        "state_partial": "훅이 일부만 등록돼 있습니다",
        "state_partial_help": "다시 설치하면 빠진 훅을 채웁니다.",
        "state_other": "다른 폴더의 Ask Me가 등록돼 있습니다",
        "state_other_help": "'이 폴더로 옮기기'를 누르면 이 폴더의 Ask Me로 바꿉니다.",
        "state_double": "다른 폴더의 Ask Me도 함께 등록돼 있습니다",
        "state_double_help": "질문마다 팝업이 두 개 뜰 수 있습니다. '이 폴더로 옮기기'를 누르면 등록을 하나로 정리합니다.",
        "state_error": "Claude Code 설정 파일을 읽지 못했습니다",
        "state_error_help": "고급 설정에서 파일 위치와 오류를 확인하세요.",
        "call_label": "실제 연결 확인",
        "call_seen": "Claude Code가 이 폴더의 훅을 마지막으로 실행한 때: {when}",
        "call_wait": "아직 확인 전입니다. Claude Code를 다시 연 뒤 대화를 한 번 주고받으면 여기에 시간이 뜹니다.",
        "call_none": "훅을 설치하고 Claude Code를 다시 열면 확인할 수 있습니다.",
        "call_before": "(지금 등록하기 전 마지막 실행: {when})",
        "today": "오늘 {time}", "date_fmt": "{m}월 {d}일 {time}",
        "move": "이 폴더로 옮기기", "install": "훅 설치", "reinstall": "훅 다시 설치", "uninstall": "훅 해제",
        "preview": "팝업 미리보기",
        "preview_help": "미리보기는 Claude에게 아무것도 보내지 않으며, 연결이 됐는지 확인할 수도 없습니다.",
        "sec_app": "'앱에서 답할게요' 버튼",
        "FOCUS_APP": "'앱에서 답할게요'로 열 앱",
        "FOCUS_APP_help": "그 앱의 창을 앞으로 가져옵니다. Orca면 질문한 곳도 엽니다. 답은 이 설정과 관계없이 질문한 에이전트에게 갑니다.",
        "pick_running": "실행 중인 앱",
        "pick_exe": "파일 선택",
        "pick_none": "창이 열린 앱이 없습니다",
        "sec_skip": "팝업을 띄우지 않을 때",
        "SKIP_FRONT": "이 앱이 맨 앞에 있을 때",
        "SKIP_FRONT_help": "한 줄에 하나씩 적습니다. Code, Code.exe, 경로 중 아무거나 적을 수 있습니다.",
        "SKIP_CWD": "이 폴더에서 실행한 에이전트",
        "SKIP_CWD_help": "고른 폴더와 하위 폴더는 제외됩니다. scratch처럼 일부만 적으면 그 글자가 들어 있는 경로가 모두 제외됩니다.",
        "add_folder": "폴더 추가",
        "IDLE_SKIP_line": "자리를 비운 지 {time} 넘으면 질문 팝업 띄우지 않기",
        "sec_time": "시간",
        "WAIT_SEC_line": "팝업은 최대 {time} 열어 두고, 그 시간이 지나면 닫기",
        "AWAY_SEC_line": "입력이 {time} 동안 없으면 열린 질문 팝업 닫기",
        "unit_s": "초", "unit_m": "분",
        "sec_general": "일반",
        "LANGUAGE": "화면 언어",
        "OFF": "새 팝업 잠시 끄기",
        "OFF_help": "훅은 그대로 두고 팝업만 멈춥니다.",
        "advanced": "고급 설정",
        "advanced_help": "훅 세부 정보, 사진 폴더, 보드 연동",
        "adv_hooks": "훅 등록 정보",
        "hooks_count": "등록된 훅: 4개 중 {count}개",
        "hooks_others": "다른 폴더에 등록된 Ask Me",
        "hooks_file": "Claude Code 설정 파일",
        "hooks_note": "설치와 해제는 다른 훅을 그대로 두고, 바꾸기 전에 설정 파일을 백업합니다. Claude Code를 다시 열면 적용됩니다.",
        "webview_other": "팝업 화면: WebKit",
        "webview_ok": "팝업 화면: WebView2", "webview_no": "팝업 화면: Windows Forms(WebView2를 찾지 못했습니다)",
        "ATTACH_DIR": "붙여 넣은 사진을 저장할 폴더",
        "ATTACH_DIR_help": "답과 함께 사진 파일 경로를 보냅니다. 없는 폴더는 처음 저장할 때 만듭니다.",
        "resolved": "실제 위치",
        "browse": "찾아보기",
        "BOARD_SYNC": "보드 연동",
        "BOARD_SYNC_help": "같은 파일 형식을 읽는 보드 프로그램을 쓸 때만 켭니다(~/.claude/board_ask).",
        "saved_state": "바뀐 값 없음",
        "unsaved_state": "바뀐 값 {count}개. 저장하면 다음 질문부터 적용됩니다.",
        "err_time": "1초부터 25분(1500초)까지 입력할 수 있습니다.",
        "err_app": "앱 이름에 쓸 수 없는 글자가 있습니다: {item}",
        "err_dir_empty": "폴더를 입력하세요.",
        "err_dir_chars": "폴더 경로에 쓸 수 없는 글자가 있습니다.",
        "err_dir_file": "같은 이름의 파일이 있어 폴더로 쓸 수 없습니다.",
        "err_fix": "빨간색으로 표시한 칸을 고친 뒤 다시 저장하세요.",
        "err_load": "설정 파일을 읽지 못해 기본값을 보여 줍니다. 저장하면 파일이 이 값으로 바뀝니다. ({error})",
        "installed": "훅을 설치했습니다. Claude Code를 다시 열면 적용됩니다.",
        "uninstalled": "훅을 해제했습니다. Claude Code를 다시 열면 적용됩니다.",
        "moved": "다른 폴더에 있던 Ask Me 등록을 이 폴더로 옮겼습니다. Claude Code를 다시 열면 적용됩니다.",
        "still_other": "다른 폴더의 Ask Me는 아직 등록돼 있습니다: {paths}",
        "backup": "백업",
        "nochange": "이미 그 상태라 바꾼 내용이 없습니다.",
        "hook_failed": "훅 설정을 바꾸지 못했습니다: {error}",
        "hook_unread": "훅 설정을 읽지 못했습니다: {error}",
        "failed": "작업을 마치지 못했습니다: {error}",
        "test_q": "미리보기 질문입니다. 하나를 고르고 보내 보세요.",
        "test_header": "미리보기",
        "test_a": "좋아요", "test_a_desc": "보내도 Claude에게는 가지 않습니다.",
        "test_b": "다시 볼게요", "test_b_desc": "'앱에서 답할게요'를 눌러 앱이 앞으로 나오는지도 확인할 수 있습니다.",
        "test_sent": "미리보기 답: {answer}. Claude에게는 보내지 않았습니다.",
        "test_skip": "미리보기에서 '앱에서 답할게요'를 눌러 {app} 창을 앞으로 가져오도록 요청했습니다.",
        "test_skip_none": "미리보기에서 '앱에서 답할게요'를 눌렀습니다. 앞으로 가져올 앱이 정해져 있지 않아 팝업만 닫았습니다.",
        "test_closed": "미리보기 팝업을 답 없이 닫았습니다.",
    },
    "en": {
        "title": "Ask Me settings",
        "state_all": "Registered with Claude Code",
        "state_none": "Not registered with Claude Code yet",
        "state_none_help": "Install the hooks so a popup opens when Claude Code asks you something.",
        "state_partial": "Only partly registered",
        "state_partial_help": "Install again to add the missing hooks.",
        "state_other": "Ask Me from another folder is registered",
        "state_other_help": "\"Move to this folder\" switches it to this folder.",
        "state_double": "Ask Me from another folder is registered too",
        "state_double_help": "Each question can open two popups. \"Move to this folder\" keeps only this one.",
        "state_error": "Couldn't read the Claude Code settings file",
        "state_error_help": "See Advanced settings for the file location and the error.",
        "call_label": "Live check",
        "call_seen": "Claude Code last ran this folder's hooks: {when}",
        "call_wait": "Not checked yet. Reopen Claude Code and exchange one message; the time shows up here.",
        "call_none": "Install the hooks and reopen Claude Code to check.",
        "call_before": "(Last run before the current registration: {when})",
        "today": "today {time}", "date_fmt": "{mon} {d}, {time}",
        "move": "Move to this folder", "install": "Install hooks", "reinstall": "Install again", "uninstall": "Remove hooks",
        "preview": "Preview popup",
        "preview_help": "The preview only shows the popup. Nothing is sent to Claude, and it doesn't test the connection.",
        "sec_app": "\"Answer in the app\" button",
        "FOCUS_APP": "App to bring forward",
        "FOCUS_APP_help": "Only brings the window forward. Answers go to the Claude Code session that asked, whatever this is set to.",
        "pick_running": "Running apps",
        "pick_exe": "Browse",
        "pick_none": "No apps with open windows",
        "sec_skip": "When not to show a popup",
        "SKIP_FRONT": "While one of these apps is in front",
        "SKIP_FRONT_help": "One per line. Code, Code.exe or a full path all work.",
        "SKIP_CWD": "Claude Code sessions opened in these folders",
        "SKIP_CWD_help": "An added folder skips its subfolders too. Part of a name, such as scratch, skips every path containing it.",
        "add_folder": "Add folder",
        "IDLE_SKIP_line": "Skip multiple-choice popups after {time} away",
        "sec_time": "Timing",
        "WAIT_SEC_line": "Keep a popup open for up to {time}, then answer in Claude Code",
        "AWAY_SEC_line": "Close open multiple-choice popups after {time} idle",
        "unit_s": "sec", "unit_m": "min",
        "sec_general": "General",
        "LANGUAGE": "Language",
        "OFF": "Pause new popups",
        "OFF_help": "Keeps the hooks and stops the popups.",
        "advanced": "Advanced settings",
        "advanced_help": "Hook details, image folder, board sync",
        "adv_hooks": "Hook registration",
        "hooks_count": "Registered hooks: {count} of 4",
        "hooks_others": "Ask Me registered from other folders",
        "hooks_file": "Claude Code settings file",
        "hooks_note": "Installing and removing keep your other hooks and back up the settings file first. Reopen Claude Code to apply.",
        "webview_other": "Popup window: WebKit",
        "webview_ok": "Popup window: WebView2", "webview_no": "Popup window: Windows Forms (WebView2 not found)",
        "ATTACH_DIR": "Folder for pasted images",
        "ATTACH_DIR_help": "The answer includes the image file paths. The folder is created on the first save.",
        "resolved": "Full path",
        "browse": "Browse",
        "BOARD_SYNC": "Board sync",
        "BOARD_SYNC_help": "Only for a board app that reads the same file format (~/.claude/board_ask).",
        "saved_state": "No changes",
        "unsaved_state": "{count} changed. Saved values apply from the next question.",
        "err_time": "Enter a time from 1 second to 25 minutes (1500 seconds).",
        "err_app": "The app name has characters that aren't allowed: {item}",
        "err_dir_empty": "Enter a folder.",
        "err_dir_chars": "The folder path has characters that aren't allowed.",
        "err_dir_file": "A file with this name exists, so it can't be used as a folder.",
        "err_fix": "Fix the fields marked in red, then save again.",
        "err_load": "Couldn't read the saved settings file, so the defaults are shown. Saving replaces it with these values. ({error})",
        "installed": "Hooks installed. Reopen Claude Code to apply.",
        "uninstalled": "Hooks removed. Reopen Claude Code to apply.",
        "moved": "Moved the other folder's registration here. Reopen Claude Code to apply.",
        "still_other": "Ask Me from another folder is still registered: {paths}",
        "backup": "Backup",
        "nochange": "Already in that state. Nothing changed.",
        "hook_failed": "Couldn't change the hook settings: {error}",
        "hook_unread": "{error}",
        "failed": "{error}",
        "test_q": "This is a preview question. Pick one and send it.",
        "test_header": "Preview",
        "test_a": "Looks good", "test_a_desc": "After you send, the settings window shows what you picked.",
        "test_b": "Check again", "test_b_desc": "You can also try \"Answer in the app\" to check app switching.",
        "test_sent": "Preview answer: {answer}. Nothing was sent to Claude.",
        "test_skip": "You chose \"Answer in the app\" in the preview. Asked {app} to come forward.",
        "test_skip_none": "You chose \"Answer in the app\" in the preview. No app is set, so the popup just closed.",
        "test_closed": "The preview closed without an answer.",
    },
}
LANGUAGES = [{"value": "ko", "label": "한국어"}, {"value": "en", "label": "English"}]
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def app_name(text):
    """'Orca', 'orca.exe', '"C:\\x\\Orca.exe"' -> 'Orca'. The popup looks windows up by process name."""
    item = text.strip().strip('"').strip()
    item = re.split(r"[\\/]", item)[-1]
    return re.sub(r"(?i)\.exe$", "", item).strip()


def exe_name(text):
    """Same inputs -> 'orca.exe', which is how the foreground app is compared."""
    name = app_name(text)
    if os.name != "nt":
        return name
    return name + ".exe" if name else ""


def split_time(seconds):
    """1500 -> ('25', 'm'); 90 -> ('90', 's')."""
    return (str(seconds // 60), "m") if seconds >= 60 and seconds % 60 == 0 else (str(seconds), "s")


def to_form(config):
    """Saved values as the strings and booleans the form shows."""
    base = ask_config.default_values()
    values = {key: "\n".join(config[key]) if key in LISTS or key == "SKIP_WORDS" else config[key]
              for key in config if key not in NUMBERS}
    for key in NUMBERS:
        seconds = config[key]
        if key in SWITCHES:
            values[key + "_on"] = seconds > 0
            seconds = seconds or base[key] or 60
        values[key], values[key + "_unit"] = split_time(seconds)
    values["OFF"] = OFF.exists()
    return values


def read_time(raw, key, text):
    if key in SWITCHES and (raw.get(key + "_on") is False or
                            (key + "_on" not in raw and str(raw.get(key, "")).strip() == "0")):
        return 0
    item = str(raw.get(key, "")).strip()
    if not re.fullmatch(r"\d{1,5}", item):
        raise ask_config.SettingError(key, text["err_time"])
    seconds = int(item) * (60 if raw.get(key + "_unit") == "m" else 1)
    if not 1 <= seconds <= MAX_SEC:
        raise ask_config.SettingError(key, text["err_time"])
    return seconds


def from_form(raw, language):
    """Form values to settings. Raises SettingError with a message in the window language."""
    text = TEXT[language if language in TEXT else "en"]
    base = ask_config.default_values()
    errors = {}

    def check(key, fn):
        try:
            return fn()
        except ask_config.SettingError as error:
            errors.setdefault(key, str(error))
            return None

    values = {key: check(key, lambda key=key: read_time(raw, key, text)) for key in NUMBERS}
    for key in LISTS:
        items = []
        for line in str(raw.get(key, "")).splitlines():
            item = line.strip().strip('"').strip() if key == "SKIP_CWD" else exe_name(line)
            if key == "SKIP_FRONT" and BAD_NAME.search(item):
                errors.setdefault(key, text["err_app"].format(item=line.strip()))
            if item and item.casefold() not in {x.casefold() for x in items}:
                items.append(item)
        values[key] = items
    # Words: a form that doesn't show them keeps what is saved.
    current = ask_config.load()[0]
    if "SKIP_WORDS" in raw:
        words = []
        for line in str(raw["SKIP_WORDS"]).splitlines():
            if line.strip() and line.strip().casefold() not in {x.casefold() for x in words}:
                words.append(line.strip())
        values["SKIP_WORDS"] = words
    else:
        values["SKIP_WORDS"] = current["SKIP_WORDS"]
    values["SKIP_WORDS_ON"] = raw["SKIP_WORDS_ON"] is True if "SKIP_WORDS_ON" in raw else current["SKIP_WORDS_ON"]
    # Only Orca's settings and the panel show this switch; the settings window keeps what is saved.
    values["ORCA_OTHER_CHATS"] = (raw["ORCA_OTHER_CHATS"] is True if "ORCA_OTHER_CHATS" in raw
                                  else current["ORCA_OTHER_CHATS"])
    focus = app_name(str(raw.get("FOCUS_APP", "")))
    if BAD_NAME.search(focus) or ":" in focus:
        errors.setdefault("FOCUS_APP", text["err_app"].format(item=focus))
    values["FOCUS_APP"] = focus
    folder = str(raw.get("ATTACH_DIR", "")).strip()
    if not folder:
        errors.setdefault("ATTACH_DIR", text["err_dir_empty"])
    elif re.search(r'[<>"|?*]', folder) or ":" in folder[2:] or (":" in folder[:2] and not re.match(r"[A-Za-z]:", folder)):
        errors.setdefault("ATTACH_DIR", text["err_dir_chars"])
    elif ask_config.attach_path(folder).is_file():
        errors.setdefault("ATTACH_DIR", text["err_dir_file"])
    values["ATTACH_DIR"] = folder
    if errors:
        # Report every field at once, in the order they appear in the window.
        order = ["FOCUS_APP", "SKIP_FRONT", "SKIP_CWD", "IDLE_SKIP", "WAIT_SEC", "AWAY_SEC", "ATTACH_DIR"]
        ordered = {key: errors[key] for key in sorted(errors, key=lambda k: order.index(k) if k in order else 99)}
        first = next(iter(ordered))
        raise ask_config.SettingError(first, ordered[first], ordered)
    values["LANGUAGE"] = raw.get("LANGUAGE") if raw.get("LANGUAGE") in ask_config.LABELS else base["LANGUAGE"]
    values["BOARD_SYNC"] = raw.get("BOARD_SYNC") is True
    ask_config.validate(values, base)
    return values


def set_paused(paused):
    if paused:
        OFF.touch()
    else:
        OFF.unlink(missing_ok=True)


SYSTEM_APPS = {"applicationframehost", "textinputhost", "shellexperiencehost", "searchhost", "startmenuexperiencehost",
               "msedgewebview2", "lockapp", "systemsettings", "python", "pythonw", "powershell", "conhost"}


def running_apps():
    """Names of apps with a visible top-level window, for the skip list's picker. Names only, no window titles. Never
    Orca: the switch decides for Orca (ask_config.without_orca)."""
    return ask_config.without_orca(visible_apps())


def visible_apps():
    if os.name != "nt":
        try:
            if sys.platform == "darwin":
                result = subprocess.run(["lsappinfo", "list"], capture_output=True, text=True, timeout=4)
                # "Foreground" is an app with a Dock icon; the rest are helpers and background services.
                names = re.findall(r'^\s*\d+\) "([^"]+)" ASN:(?:(?!^\s*\d+\) ).)*?type="Foreground"',
                                   result.stdout, re.MULTILINE | re.DOTALL)
                return sorted(set(names), key=str.casefold)
            if sys.platform == "linux" and os.environ.get("DISPLAY"):
                result = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", "."],
                                        capture_output=True, text=True, timeout=4)
                names = set()
                for wid in result.stdout.splitlines()[:100]:
                    if not wid.isdecimal():
                        continue
                    owner = subprocess.run(["xprop", "-id", wid, "_NET_WM_PID"],
                                           capture_output=True, text=True, timeout=2)
                    pid = re.search(r"_NET_WM_PID\([^)]*\)\s*=\s*(\d+)", owner.stdout)
                    if pid:
                        name = Path("/proc", pid[1], "comm").read_text(encoding="utf-8").strip()
                        if name and name.casefold() not in SYSTEM_APPS:
                            names.add(name)
                return sorted(names, key=str.casefold)
        except (OSError, subprocess.TimeoutExpired):
            pass
        return []
    import ctypes
    from ctypes import wintypes
    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    kernel.OpenProcess.restype = ctypes.c_void_p
    names = {}

    def visit(window, _):
        try:
            if not user.IsWindowVisible(window) or not user.GetWindowTextLengthW(window) or user.GetWindow(window, 4):
                return True
            pid = wintypes.DWORD()
            user.GetWindowThreadProcessId(window, ctypes.byref(pid))
            handle = kernel.OpenProcess(0x1000, False, pid.value)
            if not handle:
                return True
            try:
                buffer = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(len(buffer))
                if kernel.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, buffer, ctypes.byref(size)):
                    name = app_name(buffer.value)
                    if name and name.casefold() not in SYSTEM_APPS:
                        names.setdefault(name.casefold(), name)
            finally:
                kernel.CloseHandle(ctypes.c_void_p(handle))
        except Exception:
            pass
        return True

    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
    user.EnumWindows(callback, 0)
    return sorted(names.values(), key=str.casefold)


def stamp_time(path):
    try:
        return datetime.fromisoformat(json.loads(path.read_text(encoding="utf-8"))["time"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def last_call():
    return stamp_time(ask_config.LAST_CALL)


def when_text(moment, text, now=None):
    now = now or datetime.now()
    clock = moment.strftime("%H:%M")
    if moment.date() == now.date():
        return text["today"].format(time=clock)
    return text["date_fmt"].format(m=moment.month, mon=MONTHS[moment.month - 1], d=moment.day, time=clock)


def hooks(settings_path, language):
    """Hook state for the window. Registration (from settings.json) and the live check (from ask_config.LAST_CALL) stay separate."""
    text = TEXT[language]
    state = manage_hooks.status(settings_path)
    count = sum(state["ours"].values())
    full = count == len(manage_hooks.EVENTS)
    if state["error"]:
        level, key = "error", "state_error"
    elif state["others"]:
        level, key = "other", "state_double" if count else "state_other"
    elif full:
        level, key = "all", "state_all"
    elif count:
        level, key = "partial", "state_partial"
    else:
        level, key = "none", "state_none"
    called, registered = last_call(), stamp_time(manage_hooks.REGISTERED)
    # Only a hook run after the current registration counts; an older run is shown as history.
    current = called and (registered is None or called > registered)
    if current and count:
        live, live_ok = text["call_seen"].format(when=when_text(called, text)), True
    else:
        live, live_ok = text["call_wait" if count else "call_none"], False
        if called and count:
            live += " " + text["call_before"].format(when=when_text(called, text))
    primary = {"none": text["install"], "partial": text["reinstall"], "other": text["move"]}.get(level)
    return {"level": level, "title": text[key], "help": text.get(key + "_help", ""),
            "count": count, "count_line": text["hooks_count"].format(count=count),
            "error": state["error"], "settings": state["settings"], "others": state["others"],
            "live": live, "live_ok": live_ok, "primary": primary,
            "secondary": text["reinstall"] if level in ("all", "error") else ""}


def change_hooks(settings_path, install, language):
    """Returns (kind, message, detail). detail holds the backup path, shown in smaller text."""
    text = TEXT[language]
    before = manage_hooks.status(settings_path)["others"]
    try:
        changed, backup, _ = manage_hooks.change(Path(settings_path), install, language)
    except (OSError, ValueError) as error:
        return "error", text["hook_failed"].format(error=error), ""
    left = manage_hooks.status(settings_path)["others"]
    detail = f"{text['backup']}: {backup}" if changed and backup else ""
    if not changed:
        message = text["nochange"]
    else:
        message = text["moved" if install and before and not left else "installed" if install else "uninstalled"]
    if left:
        message += " " + text["still_other"].format(paths=", ".join(left))
        return ("ok" if install else "error"), message, detail
    return "ok", message, detail
