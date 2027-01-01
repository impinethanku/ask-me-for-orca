"""The OpenCode side: one plugin file in OpenCode's own plugins folder (see opencode-ask-me.js)."""

import os
import json
from pathlib import Path
import sys

import ask_config

SOURCE = ask_config.HERE / "opencode-ask-me.js"
MARK = "// Ask Me for OpenCode"


def folder():
    given = os.environ.get("ASK_POPUP_OPENCODE")  # For tests.
    if given:
        return Path(given)
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"


def target():
    return folder() / "plugins" / "ask-me.js"


def wanted():
    def js(path):
        if os.name == "nt":
            return str(path).replace("\\", "/").replace('"', '\\"')
        return json.dumps(str(path), ensure_ascii=False)[1:-1]
    text = SOURCE.read_text(encoding="utf-8")
    if os.name != "nt":
        text = text.replace('process.platform !== "win32"',
                            '!["win32", "darwin", "linux"].includes(process.platform)')
    return text.replace("__PYTHON__", js(sys.executable)).replace("__APP__", js(ask_config.HERE))


def installed():
    try:
        return target().read_text(encoding="utf-8").startswith(MARK)
    except (OSError, ValueError):
        return False


def status():
    return {"found": folder().is_dir(), "on": installed(), "file": str(target())}


def install():
    path = target()
    if path.exists() and not installed():
        raise OSError(ask_config.error_text("file_taken", path=path))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(wanted().encode("utf-8"))  # write_text(newline=) needs Python 3.10; macOS has 3.9.
    os.replace(temporary, path)


def uninstall():
    if installed():
        target().unlink()


def refresh():
    """After an update of Ask Me: the file there becomes this version's."""
    if installed() and target().read_text(encoding="utf-8") != wanted():
        install()
