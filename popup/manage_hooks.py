"""Register or remove Ask Me hooks in Claude Code user settings."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

import ask_config
import opencode

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "ask_popup.py"
# When this copy's registration last changed. A hook run recorded before this time doesn't prove the current registration works.
REGISTERED = HERE / "ask-popup.registered"
# Other copies' hooks that install replaced, so removal can put them back.
DISPLACED = HERE / "displaced.json"
EVENTS = {
    "PreToolUse": ("pre", "AskUserQuestion", 1600),
    "Stop": ("stop", None, 1600),
    "UserPromptSubmit": ("close", None, 10),
    # Answered in the app: takes the question off the plugin's list.
    "PostToolUse": ("done", "AskUserQuestion", 10),
}


def is_ours(handler, mode):
    if handler.get("type") != "command":
        return False
    args = handler.get("args")
    if isinstance(args, list) and len(args) == 2 and args[1] == mode and isinstance(args[0], str):
        path = args[0]
    elif args is None and isinstance(handler.get("command"), str):
        # Older manual registration for this same copy of ask_popup.py.
        if os.name != "nt":
            try:
                parts = shlex.split(handler["command"])
            except ValueError:
                return False
            if len(parts) != 3 or parts[2] != mode or not Path(parts[0]).name.startswith(("python", "py")):
                return False
            path = parts[1]
        else:
            match = re.fullmatch(r'(?:python(?:\.exe)?|py(?:\.exe)?)\s+["\']?(.+?)["\']?\s+' + mode,
                                 handler["command"], re.IGNORECASE)
            if not match:
                return False
            path = match[1]
    else:
        return False
    return Path(path).is_absolute() and Path(path).resolve() == SCRIPT


def is_other_copy(handler, mode):
    """A registration of this mode for some other copy of ask_popup.py (command string or args)."""
    path = hook_path(handler)
    if not path or Path(path.replace("\\", "/")).name.lower() != "ask_popup.py" or is_ours(handler, mode):
        return False
    args = handler.get("args")
    if isinstance(args, list):
        return mode in [a for a in args if isinstance(a, str)]
    return bool(re.search(r"\s['\"]?" + mode + r"['\"]?\s*$", handler.get("command") or ""))


def check_groups(event, groups, language=None):
    if not isinstance(groups, list):
        raise ValueError(ask_config.error_text("groups_list", language, event=event))
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            raise ValueError(ask_config.error_text("group_bad", language, event=event))
        if any(not isinstance(handler, dict) for handler in group["hooks"]):
            raise ValueError(ask_config.error_text("command_bad", language, event=event))


def group_keys(group):
    return {key: value for key, value in group.items() if key != "hooks"}


def merge(settings, install, records=(), language=None):
    """Edit settings in place so that every other hook keeps its group and its position.

    Install puts this copy's hook where this copy or another copy already is (else in a new group at the
    end) and returns a record of each other copy's hook it took out. Removal takes those records and puts
    the hooks back where they were."""
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(ask_config.error_text("hooks_object", language))
    taken = []
    for event, (mode, matcher, timeout) in EVENTS.items():
        groups = hooks.get(event, [])
        check_groups(event, groups, language)
        emptied = []  # Groups this call left without hooks. Empty groups that were already there stay.
        groups = [{**group, "hooks": list(group["hooks"])} for group in groups]
        before = json.dumps(groups, sort_keys=True)
        if install:
            if os.name == "nt":
                ours = {"type": "command", "command": sys.executable, "args": [str(SCRIPT), mode], "timeout": timeout}
            else:
                ours = {"type": "command",
                        "command": " ".join(shlex.quote(part) for part in (sys.executable, str(SCRIPT), mode)),
                        "timeout": timeout}
            if mode == "stop":
                ours["asyncRewake"] = True
            placed = False
            original = [list(group["hooks"]) for group in groups]
            for number, group in enumerate(groups):
                kept = []
                for index, handler in enumerate(original[number]):
                    other = is_other_copy(handler, mode)
                    if not other and not is_ours(handler, mode):
                        kept.append(handler)
                        continue
                    if other:
                        taken.append({"event": event, "handler": handler, "keys": group_keys(group),
                                      "group": number, "swapped": not placed,
                                      "before": original[number][:index], "after": original[number][index + 1:]})
                    if not placed:
                        kept.append(ours)
                        placed = True
                if original[number] and not kept:
                    emptied.append(group)
                group["hooks"] = kept
            groups = [group for group in groups if group not in emptied]
            if not placed:
                groups.append({**({"matcher": matcher} if matcher else {}), "hooks": [ours]})
        else:
            mine = [record for record in records if record["event"] == event]
            for record in mine:
                restore(groups, record, mode)
            for group in groups:
                kept = [handler for handler in group["hooks"] if not is_ours(handler, mode)]
                if group["hooks"] and not kept:
                    emptied.append(group)
                group["hooks"] = kept
            groups = [group for group in groups if group["hooks"] or group not in emptied]
        if groups:
            hooks[event] = groups
        elif event in hooks and json.dumps(groups, sort_keys=True) != before:
            hooks.pop(event)
    if hooks or "hooks" in settings:
        settings["hooks"] = hooks
    return taken


def restore(groups, record, mode):
    """Put one other copy's hook back where install found it."""
    handler = record["handler"]
    if any(handler in group["hooks"] for group in groups):
        return  # Someone registered it again since.
    if record.get("swapped"):  # This copy's hook stands in its place.
        for group in groups:
            for index, current in enumerate(group["hooks"]):
                if is_ours(current, mode):
                    group["hooks"][index] = handler
                    return
    for group in groups:
        if group_keys(group) != record["keys"]:
            continue
        hooks = group["hooks"]
        before = [hooks.index(other) for other in record["before"] if other in hooks]
        after = [hooks.index(other) for other in record["after"] if other in hooks]
        if before or after:
            hooks.insert(max(before) + 1 if before else min(after), handler)
            return
    groups.insert(min(record["group"], len(groups)), {**record["keys"], "hooks": [handler]})


def load_displaced():
    """Records of the hooks install took out (see merge). v0.1.0 stored whole groups per event.
    A file that can't be read right now raises, so that removal doesn't delete records it never saw."""
    try:
        saved = json.loads(DISPLACED.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return []
    if isinstance(saved, list):
        return saved
    return [{"event": event, "handler": handler, "keys": group_keys(group), "group": sys.maxsize,
             "before": group["hooks"][:index], "after": []}
            for event, groups in saved.items() for group in groups
            for index, handler in enumerate(group["hooks"])]


def hook_path(handler):
    """Script path of a command hook that runs some copy of ask_popup.py, else None."""
    if not isinstance(handler, dict) or handler.get("type") != "command":
        return None
    args = handler.get("args")
    parts = [a for a in args if isinstance(a, str)] if isinstance(args, list) else []
    parts.append(handler.get("command") if isinstance(handler.get("command"), str) else "")
    for part in parts:
        match = re.search(r""""([^"]*ask_popup\.py)"|'([^']*ask_popup\.py)'|([A-Za-z]:[\\/][^"']*?ask_popup\.py|\S*ask_popup\.py)""", part, re.IGNORECASE)
        if match:
            return next(group for group in match.groups() if group)
    return None


def status(path):
    """Which of this copy's hooks are registered, and any other Ask Me copies."""
    path = Path(path).expanduser().resolve()
    result = {"settings": str(path), "ours": {event: False for event in EVENTS}, "others": [], "error": ""}
    try:
        settings = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return result
    except (OSError, ValueError) as error:
        result["error"] = str(error)
        return result
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    for event, (mode, _, _) in EVENTS.items():
        groups = hooks.get(event) if isinstance(hooks, dict) else None
        for group in groups if isinstance(groups, list) else []:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            for handler in handlers if isinstance(handlers, list) else []:
                if not isinstance(handler, dict):
                    continue
                if is_ours(handler, mode):
                    result["ours"][event] = True
                else:
                    other = hook_path(handler)
                    if other and other not in result["others"]:
                        result["others"].append(other)
    return result


def update(path, install):
    changed, backup, path = change(path, install)
    if changed is None:
        return "Settings file is absent."
    if not changed:
        return "No changes needed."
    return f"Updated {path}" + (f"\nBackup: {backup}" if backup else "")


def change(path, install, language=None):
    """Apply install or removal. Returns (changed, backup, path); changed is None for a missing file.
    Only the hook entries change: the rest of the file is read now and written back as it is."""
    path = path.expanduser().resolve()
    try:
        original = path.read_bytes()
    except FileNotFoundError:
        original = None
    if original is None and not install:
        return None, None, path
    settings = json.loads(original.decode("utf-8-sig")) if original is not None else {}
    if not isinstance(settings, dict):
        raise ValueError(ask_config.error_text("settings_object", language))
    before = json.dumps(settings, ensure_ascii=False, sort_keys=True)
    records = load_displaced()
    if install:
        records += [new for new in merge(settings, True, language=language)
                    if not any((old["event"], old["handler"]) == (new["event"], new["handler"]) for old in records)]
    else:
        # A copy whose script was deleted since would only fail on every hook run.
        merge(settings, False, [record for record in records
                                if os.path.isfile(hook_path(record["handler"]) or "")], language)
    if json.dumps(settings, ensure_ascii=False, sort_keys=True) == before:
        return False, None, path

    path.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False) as file:
        pending = Path(file.name)
        file.write((json.dumps(settings, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    try:
        if (path.read_bytes() if path.exists() else None) != original:
            raise OSError(ask_config.error_text("settings_changed", language))
        if original is not None:
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".",
                                             suffix=".bak", delete=False) as file:
                backup = Path(file.name)
                file.write(original)
        if install and records:  # Saved first: without it the replaced hooks could not be put back.
            DISPLACED.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    try:
        if not install:
            DISPLACED.unlink(missing_ok=True)
        REGISTERED.write_text(json.dumps({"time": datetime.now().isoformat(), "install": install}), encoding="utf-8")
    except OSError:
        pass
    return True, backup, path


def webview_status():
    """(exit code, message) from the WebView2 check in ask_popup_wv.ps1."""
    if os.name != "nt":
        return 0, "WebView2 is only used on Windows."
    process = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(HERE / "ask_popup_wv.ps1"), "-Check"],
        creationflags=subprocess.CREATE_NO_WINDOW,
        capture_output=True, text=True, errors="replace",
    )
    return process.returncode, (process.stdout or process.stderr).strip()


def check_webview():
    code, message = webview_status()
    print(message)
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "uninstall", "check"])
    parser.add_argument("--settings", type=Path, default=Path.home() / ".claude/settings.json")
    args = parser.parse_args()
    try:
        if args.action == "check":
            code = check_webview()
            state = status(args.settings)
            count = sum(state["ours"].values())
            print(f"Hooks for this copy: {count} of {len(EVENTS)} registered in {state['settings']}.")
            for other in state["others"]:
                print(f"Another Ask Me copy is registered: {other}")
            if state["error"]:
                print(f"Could not read the settings file: {state['error']}")
            return code
        if args.action == "install":
            check_webview()
        print(update(args.settings, install=args.action == "install"))
        if args.action == "uninstall":
            opencode.uninstall()
        return 0
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
