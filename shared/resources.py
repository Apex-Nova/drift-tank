"""Find project files both when running from source and inside the packaged app.

PyInstaller unpacks bundled files into a temp folder and stores its path in
sys._MEIPASS, so every file path must go through resource_path().
"""
import json
import os
import sys

BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def resource_path(*parts):
    return os.path.join(BASE_DIR, *parts)


# ---------- per-user saved options (volume, fullscreen, last IP...) ----------
_PREFS_FILE = os.path.join(os.path.expanduser("~"), ".drift_tank.json")
_DEFAULT_PREFS = {"volume": 0.7, "fullscreen": False, "last_ip": "", "show_fps": False, "name": ""}


_WEB_KEY = "drift_tank_prefs"


def _browser_storage():
    """Web version: the browser's localStorage. (Files written in the browser live in memory
    and vanish on reload, so options and progress would be forgotten every visit.)"""
    if sys.platform != "emscripten":
        return None
    try:
        import platform as browser        # in pygbag, platform.window is the page's window
        return browser.window.localStorage
    except Exception:
        return None


def load_prefs():
    prefs = dict(_DEFAULT_PREFS)
    try:
        storage = _browser_storage()
        if storage is not None:
            raw = storage.getItem(_WEB_KEY)
            if raw is not None and str(raw) not in ("", "null", "undefined"):
                prefs.update(json.loads(str(raw)))
        else:
            with open(_PREFS_FILE) as f:
                prefs.update(json.load(f))
    except Exception:                      # missing, unreadable or blocked storage: use defaults
        pass
    return prefs


def save_prefs(prefs):
    try:
        storage = _browser_storage()
        if storage is not None:
            storage.setItem(_WEB_KEY, json.dumps(prefs))
        else:
            with open(_PREFS_FILE, "w") as f:
                json.dump(prefs, f)
    except Exception:
        pass
