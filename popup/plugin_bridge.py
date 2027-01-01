"""Commands the Orca plugin's worker runs. Reads JSON on stdin, prints one JSON object.

  init       settings to start from (an older Ask Me copy's, if one is registered)
  apply      check and save the settings typed in Orca
  hooks      registration state
  install    register this copy's hooks; other copies' registrations are kept in displaced.json
  uninstall  remove this copy's hooks and put back what install displaced
  opencode   add or remove Ask Me's file in OpenCode's plugins folder ({on})
  preview    open a test popup that sends nothing to Claude
  form       the settings in effect and the running apps, for the panel's settings
  chat       show the chat a popup in the history came from
  draft      open the answer saved when a popup in the history ran out of time
"""

import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile

import ask_config
import ask_popup
import ask_settings
import lifecycle
import live
import manage_hooks
import opencode
from popup_session import PopupSession



# What init took from an older copy, for the worker to give Orca (worker/main.mjs removes it once Orca has it all).
PENDING = ask_config.HERE / "orca-settings.pending.json"


def claude_settings():
    path = os.environ.get("ASK_POPUP_CLAUDE_SETTINGS")
    return Path(path) if path else Path.home() / ".claude" / "settings.json"


def to_plugin(config):
    return {"language": config["LANGUAGE"], "paused": ask_settings.OFF.exists(),
            "skipApps": "\n".join(config["SKIP_FRONT"]), "orcaOtherChats": config["ORCA_OTHER_CHATS"],
            "skipFolders": "\n".join(config["SKIP_CWD"]),
            "skipWordsOn": config["SKIP_WORDS_ON"], "skipWords": "\n".join(config["SKIP_WORDS"]),
            "focusApp": config["FOCUS_APP"], "awaySkipSeconds": config["IDLE_SKIP"],
            "awayCloseSeconds": config["AWAY_SEC"], "popupSeconds": config["WAIT_SEC"],
            "imageFolder": config["ATTACH_DIR"]}


FIELDS = {"SKIP_FRONT": "skipApps", "ORCA_OTHER_CHATS": "orcaOtherChats", "SKIP_CWD": "skipFolders", "SKIP_WORDS": "skipWords", "FOCUS_APP": "focusApp",
          "IDLE_SKIP": "awaySkipSeconds", "AWAY_SEC": "awayCloseSeconds", "WAIT_SEC": "popupSeconds",
          "ATTACH_DIR": "imageFolder"}


def write_pending(handed):
    """Write PENDING whole: through a temporary file, as save_values writes the local file."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=PENDING.parent, delete=False) as file:
        temporary = Path(file.name)
        json.dump(handed, file, ensure_ascii=False)
    try:
        temporary.replace(PENDING)
    finally:
        temporary.unlink(missing_ok=True)


def init(_):
    try:
        opencode.refresh()
    except OSError:
        pass  # The file that is there goes on working.
    if not ask_config.LOCAL.exists():
        for other in manage_hooks.status(claude_settings())["others"]:
            source = Path(other).parent / "ask-popup.local.json"
            try:
                values = json.loads(source.read_text(encoding="utf-8-sig"))
                config = ask_config.validate(values, ask_config.default_values())
            except (OSError, ValueError):
                continue
            if source.with_name(ask_config.OTHER_CHATS_OFF).exists():
                config["ORCA_OTHER_CHATS"] = False
            # Which Orca profile they are for (None: the default one): the folder is shared, and the worker of another
            # profile leaves them alone. Versions before this wrote no "profile", so its being there tells them apart.
            handed = {"values": to_plugin(config), "from": str(source.parent),
                      "profile": os.environ.get("ORCA_USER_DATA_PATH") or None}
            # Once the local file is there, no later init takes these again: so they are on disk first, for the
            # worker to give Orca even if it ends before it reads this answer. Not written, nothing is saved.
            write_pending(handed)
            ask_config.save_values(values | {"ORCA_OTHER_CHATS": config["ORCA_OTHER_CHATS"]})
            return handed
    return {"values": None}


def apply(given):
    """Save the settings typed in Orca or in the panel. Returns what is in effect afterwards, not what was asked."""
    current = ask_config.load()[0]
    asked = "paused" in given
    given = to_plugin(current) | given
    result = {"errors": {}}
    # Pausing is applied on its own: a wrong value in another field must not leave popups running.
    try:
        if asked:
            ask_settings.set_paused(given.get("paused") is True)
    except OSError as error:
        result["error"] = str(error)
    language = given.get("language") if given.get("language") in ask_config.LABELS else "en"
    raw = {key: given[name] for key, name in FIELDS.items() if name in given}
    for key in ask_settings.SWITCHES:
        raw[key + "_on"] = str(raw.get(key)) != "0"
    raw.update(LANGUAGE=language, BOARD_SYNC=current["BOARD_SYNC"], SKIP_WORDS_ON=given.get("skipWordsOn") is True)
    for key in ask_settings.NUMBERS:
        raw[key + "_unit"] = "s"
    try:
        ask_config.save_values(ask_settings.from_form(raw, language))
    except ask_config.SettingError as error:
        result["errors"] = {FIELDS.get(key, key): message for key, message in error.errors.items()}
    except OSError as error:
        result["error"] = str(error)
    values = to_plugin(ask_config.load()[0])
    return result | {"paused": values["paused"], "language": values["language"], "values": values}


def said(key, error):
    return ask_settings.TEXT[ask_config.load()[0]["LANGUAGE"]][key].format(error=error)


def change_hooks(install):
    try:
        restored = not install and bool(manage_hooks.load_displaced())  # Read before the change removes it.
        return restored, manage_hooks.change(claude_settings(), install)[1]
    except (OSError, ValueError) as error:
        if ask_config.load()[0]["LANGUAGE"] != "ko":
            raise
        raise OSError(said("hook_failed", error)) from error


def hooks(_):
    state = manage_hooks.status(claude_settings())
    called = ask_settings.stamp_time(ask_config.LAST_CALL)
    registered = ask_settings.stamp_time(manage_hooks.REGISTERED)
    count = sum(state["ours"].values())
    # The system's and Python's own messages are in English: said in the chosen language first.
    why = state["error"] and said("hook_unread", state["error"])
    return {"count": count, "total": len(manage_hooks.EVENTS), "others": state["others"],
            "error": why, "settings": state["settings"], "canRestore": manage_hooks.DISPLACED.exists(),
            "paused": ask_settings.OFF.exists(), "opencode": opencode.status(),
            "lastCall": called.timestamp() * 1000 if called and count and
            (registered is None or called > registered) else None}


def install(_):
    backup = change_hooks(True)[1]
    return {"backup": str(backup or "")}


def uninstall(_):
    restored, backup = change_hooks(False)
    return {"backup": str(backup or ""), "restored": restored and bool(manage_hooks.status(claude_settings())["others"])}


def opencode_(given):
    (opencode.install if given.get("on") is True else opencode.uninstall)()
    return {"error": ""}


def preview(_):
    config = ask_config.load()[0]
    text = ask_settings.TEXT[config["LANGUAGE"]]
    spec = ask_popup.popup_spec(config, {"mode": "questions", "test": True, "questions": [{
        "header": text["test_header"], "question": text["test_q"], "multiSelect": False,
        "options": [{"label": text["test_a"], "description": text["test_a_desc"]},
                    {"label": text["test_b"], "description": text["test_b_desc"]}]}]},
        "Ask Me", "#ffd23f", away=False)
    spec["wait_sec"] = min(spec["wait_sec"], 300)
    with PopupSession("ask-popup-preview") as only:  # One preview at a time; they would share the list entry.
        if only is None:
            return {}
        live.put(live.PREVIEW, spec, "Ask Me")
        try:
            got = ask_popup.run_ui(spec, live_id=live.PREVIEW) or {}
        finally:
            live.remove(live.PREVIEW)
    return {"answer": next(iter(got["answers"].values()))} if got.get("answers") else {}


def form(_):
    """What the panel's settings start from."""
    return {"values": to_plugin(ask_config.load()[0]), "apps": ask_settings.running_apps(),
            "exe": ask_settings.exe_name("app")[3:]}


def chat(given):
    sid, terminal = given.get("chat") or "", given.get("terminal") or ""
    why = ask_popup.open_chat(sid, given.get("cwd") or "", terminal)
    # An older Orca can't open a bot group room: what open_chat says then is where to answer, not a failure.
    if why == ask_config.LABELS[ask_config.load()[0]["LANGUAGE"]]["room_open"]:
        return {"error": "", "notice": why}
    return {"error": why}


def draft(given):
    path = Path(given.get("draft") or "")
    if path.suffix != ".txt" or not path.is_file():
        return {"error": ask_config.LABELS[ask_config.load()[0]["LANGUAGE"]]["draft_gone"]}
    if os.name == "nt":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"error": ""}


def prune(given):
    """Remove an unchanged dead popup while its replacement is locked out."""
    import re
    sid = given.get("id")
    if not isinstance(sid, str) or not re.fullmatch(r"[\w-]{1,128}", sid):
        return {"removed": False}
    with live.locked(sid):
        entry = live.path(sid, "json")
        try:
            info = entry.stat()
            if (info.st_mtime_ns != int(given["mtime_ns"]) or info.st_size != given["size"] or
                    entry.read_text(encoding="utf-8") != given["original"]):
                return {"removed": False}
        except (OSError, KeyError, ValueError):
            return {"removed": False}
        live.remove(sid)
        return {"removed": True}


ACTIONS = {f.__name__.rstrip("_"): f for f in (init, apply, hooks, install, uninstall, opencode_, preview, form, chat, draft, prune)}


def main():
    ask_popup.mode = "plugin"
    lifecycle.use_screen()
    given = json.loads(sys.stdin.buffer.read().decode("utf-8-sig") or "{}")
    try:
        result = ACTIONS[sys.argv[1]](given)
    except (OSError, ValueError) as error:
        result = {"error": str(error)}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
