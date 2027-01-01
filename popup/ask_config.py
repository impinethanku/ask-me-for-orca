"""Read, validate, and save Ask Me preferences."""

from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile

HERE = Path(__file__).resolve().parent
LOCAL = HERE / "ask-popup.local.json"
DEFAULTS = HERE / "ask-popup.defaults.json"
# Beside LOCAL, there while the ORCA_OTHER_CHATS switch is off. Not a key in LOCAL: an older Ask Me refuses a key it
# doesn't know and drops the whole file, so rolling back would lose the skipped apps, folders and words.
OTHER_CHATS_OFF = "ask_popup.orca_other_chats_off"
# Written each time Claude Code runs one of this folder's hooks. The settings window shows it as the live check.
LAST_CALL = Path(os.environ.get("ASK_POPUP_LASTCALL") or HERE / "ask-popup.lastcall")  # The variable is for tests.

LIVE = HERE / "live"  # See live.py.
HISTORY = HERE / "history"

LABELS = {
    "en": {
        "question": "Question", "questions": "Questions", "close": "Close (Esc)",
        "send": "Send", "skip": "Answer in the app", "go": "Go to the chat", "view": "Answer in the chat", "note": "Free text / note",
        "room": "Answer this one in the group room", "room_open": "Open the group room in Orca", "open_orca": "Open Orca",
        "draft_gone": "The file was moved or deleted.",
        "terminal_closed": "The terminal that asked is closed, so it can't be opened.",
        "not_opened": "Not opened",
        "pick_first": "Pick an option or type an answer.", "type_first": "Type an answer or paste an image.",
        "away_note": "Closes after {time} with no input", "minutes": "{n} min", "seconds": "{n} s",
        "memo": "note", "answer": "Answer", "paste": "Paste an image with Ctrl+V",
        "remove": "Remove", "image": "See attached image", "attachment": "[Attached images]",
        "test": "Preview window. Answers don't go to Claude.", "visual": "Open the visual in Orca.",
        "fold": "Fold into an icon", "unfold": "Open the question", "settings": "Settings", "save": "Save", "cancel": "Cancel",
        "progress": "{done} answered · {left} left", "bad_type": "Only PNG, JPG, GIF, WebP and BMP images can be attached.",
        "bad_file": "The file couldn't be read.",
        "save_fail": "Not sent: the image couldn't be saved. Check the folder and send again, or remove the image. ({why})",
    },
    "ko": {
        "question": "질문", "questions": "질문", "close": "닫기 (Esc)",
        "send": "보내기", "skip": "앱에서 답할게요", "go": "채팅으로 가기", "view": "이 질문은 채팅에서 답해 주세요", "note": "직접 입력 / 메모",
        "room": "이 질문은 그룹 채팅에서 답해 주세요", "room_open": "그룹 채팅에서 확인해 주세요", "open_orca": "Orca 열기",
        "draft_gone": "파일이 옮겨졌거나 삭제됐습니다.",
        "terminal_closed": "질문한 터미널이 닫혀 있어 열 수 없습니다.",
        "not_opened": "열기 실패",
        "pick_first": "선택지를 고르거나 답을 입력해 주세요.", "type_first": "답을 입력하거나 사진을 붙여 넣어 주세요.",
        "away_note": "{time} 동안 입력이 없으면 닫힙니다", "minutes": "{n}분", "seconds": "{n}초",
        "memo": "메모", "answer": "답", "paste": "사진은 Ctrl+V로 붙여 넣을 수 있습니다",
        "remove": "빼기", "image": "참고 사진", "attachment": "[첨부 사진]",
        "test": "미리보기 창: 답은 Claude에게 가지 않습니다", "visual": "그림은 Orca에서 보세요",
        "fold": "아이콘으로 접기", "unfold": "질문 펼치기", "settings": "설정", "save": "저장", "cancel": "취소",
        "progress": "답함 {done}, 남음 {left}", "bad_type": "PNG, JPG, GIF, WebP, BMP 사진만 붙일 수 있습니다.",
        "bad_file": "파일을 읽지 못했습니다.",
        "save_fail": "보내지 못했습니다. 사진을 저장할 수 없습니다. 폴더를 확인하고 다시 보내거나 사진을 빼고 보내 주세요. ({why})",
    },
}


# What went wrong, as the panel and the settings window show it.
ERRORS = {
    "en": {
        "groups_list": "The {event} hook groups must be a list.",
        "group_bad": "Invalid hook group in {event}.",
        "command_bad": "Invalid command hook in {event}.",
        "hooks_object": "The settings hooks field must be an object.",
        "settings_object": "Claude Code settings must be a JSON object.",
        "settings_changed": "Settings changed during the update. Run the command again.",
        "file_taken": "{path} is another file. Move it first.",
        "not_from_orca": "This question did not come from an Orca chat.",
        "chat_gone": "Orca no longer has this chat.",
        "orca_exit": "orca {command} exit {code}",
        "json_object": "Settings must be a JSON object.",
        "unknown_setting": "Unknown setting or wrong value type: {key}",
        "empty_item": "{key} must contain nonempty strings.",
        "range": "{key} must be between {minimum} and 1500 seconds.",
        "empty_path": "ATTACH_DIR must be a nonempty path.",
        "language": "LANGUAGE must be en or ko.",
    },
    "ko": {
        "groups_list": "Claude Code 설정 파일의 {event} 훅 묶음이 목록이 아닙니다.",
        "group_bad": "Claude Code 설정 파일의 {event} 훅 묶음이 올바르지 않습니다.",
        "command_bad": "Claude Code 설정 파일의 {event} 명령 훅이 올바르지 않습니다.",
        "hooks_object": "Claude Code 설정 파일의 hooks 값이 객체가 아닙니다.",
        "settings_object": "Claude Code 설정 파일의 내용이 JSON 객체가 아닙니다.",
        "settings_changed": "바꾸는 사이에 설정 파일 내용이 달라졌습니다. 다시 시도해 주세요.",
        "file_taken": "같은 이름의 다른 파일이 있습니다. 먼저 옮겨 주세요: {path}",
        "not_from_orca": "이 질문은 Orca 채팅에서 온 것이 아닙니다.",
        "chat_gone": "Orca에 이 채팅이 더는 없습니다.",
        "orca_exit": "Orca 명령이 실패했습니다(orca {command}, 종료 코드 {code}).",
        "orca_timeout": "Orca가 제때 답하지 않았습니다. 다시 시도해 주세요.",
        "json_object": "Ask Me 설정 파일의 내용이 JSON 객체가 아닙니다.",
        "unknown_setting": "알 수 없는 설정이거나 값의 형식이 맞지 않습니다: {key}",
        "empty_item": "비어 있거나 글자가 아닌 항목이 있습니다: {key}",
        "range": "값은 {minimum}초부터 1500초 사이여야 합니다: {key}",
        "empty_path": "폴더 경로를 입력하세요: ATTACH_DIR",
        "language": "LANGUAGE 값은 en 또는 ko 중 하나여야 합니다.",
    },
}


def error_text(error_key, language=None, **values):
    return ERRORS[language or load()[0]["LANGUAGE"]][error_key].format(**values)


ORCA_APPS = {"orca", "orca-ide"}  # orca-ide is Orca's program name on Linux.


def without_orca(apps):
    """The app list less Orca, however it was written: orca, Orca.exe, Orca.app or a full path. Whether a question pops
    up while Orca is in front is the ORCA_OTHER_CHATS switch's to decide, so an older list's Orca is dropped."""
    def name(app):
        last = re.split(r"[\\/]", app.strip().strip('"').strip().rstrip("\\/"))[-1]
        return re.sub(r"(?i)\.(exe|app)$", "", last).strip().casefold()
    return [app for app in apps if name(app) not in ORCA_APPS]


class SettingError(ValueError):
    """A rejected value. key names the field so the settings window can mark it."""

    def __init__(self, key, message, errors=None):
        super().__init__(message)
        self.key = key
        self.errors = errors or {key: message}  # Every rejected field when the form had more than one.


def validate(values, defaults):
    if not isinstance(values, dict):
        raise ValueError(error_text("json_object", defaults["LANGUAGE"]))
    language = values.get("LANGUAGE") if values.get("LANGUAGE") in ("en", "ko") else defaults["LANGUAGE"]
    for key, value in values.items():
        if key not in defaults or type(value) is not type(defaults[key]):
            raise SettingError(key, error_text("unknown_setting", language, key=key))
        if isinstance(value, list) and any(not isinstance(item, str) or not item for item in value):
            raise SettingError(key, error_text("empty_item", language, key=key))
    config = defaults | values
    config["SKIP_FRONT"] = without_orca(config["SKIP_FRONT"])
    # The installed hooks allow 1600 seconds including setup and fallback.
    for key in ("WAIT_SEC", "IDLE_SKIP", "AWAY_SEC"):
        minimum = 1 if key == "WAIT_SEC" else 0
        if not minimum <= config[key] <= 1500:
            raise SettingError(key, error_text("range", language, key=key, minimum=minimum))
    if not config["ATTACH_DIR"].strip():
        raise SettingError("ATTACH_DIR", error_text("empty_path", language))
    if config["LANGUAGE"] not in LABELS:
        raise SettingError("LANGUAGE", error_text("language", language))
    return config


def load():
    defaults = json.loads(DEFAULTS.read_text(encoding="utf-8-sig"))
    values = None
    try:
        values = json.loads(LOCAL.read_text(encoding="utf-8-sig"))
        config, error = validate(values, defaults), None
    except FileNotFoundError:
        config, error = defaults, None
    except (OSError, ValueError) as failed:
        config, error = defaults, str(failed)
        if isinstance(values, dict) and values.get("LANGUAGE") in ("en", "ko"):
            config["LANGUAGE"] = values["LANGUAGE"]  # The reason is said in it, so everything around it is too.
    if LOCAL.with_name(OTHER_CHATS_OFF).exists():
        config["ORCA_OTHER_CHATS"] = False
    return config, error


def record_call(event):
    try:
        LAST_CALL.write_text(json.dumps({"time": datetime.now().isoformat(), "event": event}),
                             encoding="utf-8")
    except OSError:
        pass


def default_values():
    return json.loads(DEFAULTS.read_text(encoding="utf-8-sig"))


def attach_path(value):
    """Where pasted images go. Relative paths are based on this folder."""
    return HERE / os.path.expanduser(os.path.expandvars(value.strip()))


def save(text):
    save_values(json.loads(text))


def save_values(values):
    """Write the local file. Keys already in it and values that differ from the defaults are kept. The
    ORCA_OTHER_CHATS switch is a file of its own (OTHER_CHATS_OFF), changed after the local file: if that fails, the
    rest stays saved, the switch keeps its old value and the OSError reaches the caller."""
    base = default_values()
    validate(values, base)
    if "SKIP_FRONT" in values:
        values = values | {"SKIP_FRONT": without_orca(values["SKIP_FRONT"])}
    try:
        existing = json.loads(LOCAL.read_text(encoding="utf-8-sig"))
        existing = existing if isinstance(existing, dict) else {}
    except (OSError, ValueError):
        existing = {}
    kept = {key: value for key, value in values.items()
            if key != "ORCA_OTHER_CHATS" and (key in existing or base.get(key) != value)}
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=HERE, delete=False) as file:
        temporary = Path(file.name)
        json.dump(kept, file, ensure_ascii=False, indent=2)
        file.write("\n")
    try:
        temporary.replace(LOCAL)
    finally:
        temporary.unlink(missing_ok=True)
    if values.get("ORCA_OTHER_CHATS") is False:
        LOCAL.with_name(OTHER_CHATS_OFF).touch()
    elif "ORCA_OTHER_CHATS" in values:
        LOCAL.with_name(OTHER_CHATS_OFF).unlink(missing_ok=True)
