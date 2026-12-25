"""Find installed games by scanning launcher install locations (read-only).

Sources: Steam (libraryfolders.vdf), Epic (manifests), GOG / Battle.net / Riot / EA / Ubisoft / Rockstar
(registry uninstall entries by publisher) and Xbox (XboxGames and .GamingRoot folders on every drive).
"""

import glob
import json
import os
import re
import string

try:
    import winreg
except ImportError:  # not Windows: only the folder-based sources work
    winreg = None

_SKIP_STEAM = {"steamworks shared", "steam controller configs"}
_LAUNCHER_WORDS = ("launcher", "galaxy", "battle.net", "app", "client", "connect")
_PUBLISHERS = {
    "gog": "GOG",
    "blizzard": "Battle.net",
    "riot": "Riot",
    "electronic arts": "EA",
    "ubisoft": "Ubisoft",
    "rockstar": "Rockstar",
    "cd projekt": "GOG",
}


def _steam(add):
    if not winreg:
        return
    roots = set()
    for hive, key in [
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
    ]:
        try:
            with winreg.OpenKey(hive, key) as k:
                for name in ("SteamPath", "InstallPath"):
                    try:
                        roots.add(winreg.QueryValueEx(k, name)[0])
                    except OSError:
                        pass
        except OSError:
            pass
    libs = set()
    for r in roots:
        vdf = os.path.join(r, "steamapps", "libraryfolders.vdf")
        if os.path.exists(vdf):
            with open(vdf, encoding="utf-8", errors="ignore") as f:
                libs |= {
                    p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', f.read())
                }
        libs.add(r)
    for lib in libs:
        common = os.path.join(lib, "steamapps", "common")
        if os.path.isdir(common):
            for d in os.listdir(common):
                if d.lower() not in _SKIP_STEAM:
                    add(os.path.join(common, d), "Steam")


def _epic(add):
    for f in glob.glob(r"C:\ProgramData\Epic\EpicGamesLauncher\Data\Manifests\*.item"):
        try:
            with open(f, encoding="utf-8") as fh:
                add(json.load(fh).get("InstallLocation"), "Epic")
        except (OSError, ValueError):
            pass


def _registry(add):
    if not winreg:
        return
    for hive, base in [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]:
        try:
            k = winreg.OpenKey(hive, base)
        except OSError:
            continue
        for i in range(winreg.QueryInfoKey(k)[0]):
            try:
                with winreg.OpenKey(k, winreg.EnumKey(k, i)) as s:
                    vals = {}
                    for n in ("Publisher", "InstallLocation", "DisplayName"):
                        try:
                            vals[n] = winreg.QueryValueEx(s, n)[0]
                        except OSError:
                            pass
            except OSError:
                continue
            pub = (vals.get("Publisher") or "").lower()
            for needle, src in _PUBLISHERS.items():
                name = (vals.get("DisplayName") or "").lower()
                if (
                    needle in pub
                    and vals.get("InstallLocation")
                    and not any(w in name for w in _LAUNCHER_WORDS)
                ):
                    add(vals["InstallLocation"], src)


def _xbox(add):
    for drive in string.ascii_uppercase:
        root = f"{drive}:\\"
        if not os.path.exists(root):
            continue
        candidates = [os.path.join(root, "XboxGames")]
        gr = os.path.join(root, ".GamingRoot")
        if os.path.exists(gr):
            try:
                with open(gr, "rb") as f:
                    txt = f.read()[8:].decode("utf-16-le", errors="ignore").strip("\x00")
                if txt:
                    candidates.append(os.path.join(root, txt.split("\x00")[0]))
            except OSError:
                pass
        for c in candidates:
            if os.path.isdir(c):
                for d in os.listdir(c):
                    add(os.path.join(c, d), "Xbox")


def scan():
    """{folder: launcher} for every installed game found."""
    found = {}

    def add(path, source):
        if path and os.path.isdir(path):
            found.setdefault(os.path.normpath(path), source)

    for fn in (_steam, _epic, _registry, _xbox):
        try:
            fn(add)
        except Exception:
            pass
    return found
