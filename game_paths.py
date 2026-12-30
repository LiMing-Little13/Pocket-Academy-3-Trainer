import os
import re
from pathlib import Path


GAME_DIR_NAME = "Pocket Academy 3"
GAME_ROOT_ENV = "PA3_GAME_ROOT"
GAME_SAVES_ENV = "PA3_GAME_SAVES"
_LIBRARY_PATH_PATTERN = re.compile(r'"path"\s+"((?:[^"\\]|\\.)*)"')
_REGISTRY_LOCATIONS = (
    (r"HKEY_CURRENT_USER", r"Software\Valve\Steam", "SteamPath"),
    (r"HKEY_LOCAL_MACHINE", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
    (r"HKEY_LOCAL_MACHINE", r"SOFTWARE\Valve\Steam", "InstallPath"),
)


def _steam_roots():
    try:
        import winreg
    except ImportError:
        return []
    roots = []
    for hive_name, key_path, value_name in _REGISTRY_LOCATIONS:
        hive = getattr(winreg, hive_name, None)
        if hive is None:
            continue
        try:
            with winreg.OpenKey(hive, key_path) as key:
                value, _kind = winreg.QueryValueEx(key, value_name)
        except OSError:
            continue
        if isinstance(value, str) and value.strip():
            roots.append(Path(value))
    return roots


def _library_roots(steam_root):
    libraries = [steam_root]
    try:
        text = (steam_root / "steamapps" / "libraryfolders.vdf").read_text(
            encoding="utf-8", errors="replace"
        )
    except OSError:
        return libraries
    for raw in _LIBRARY_PATH_PATTERN.findall(text):
        path = Path(raw.replace("\\\\", "\\"))
        if path not in libraries:
            libraries.append(path)
    return libraries


def detect_game_root():
    override = os.environ.get(GAME_ROOT_ENV, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    for steam_root in _steam_roots():
        try:
            libraries = _library_roots(steam_root.resolve())
        except OSError:
            continue
        for library in libraries:
            candidate = library / "steamapps" / "common" / GAME_DIR_NAME
            try:
                if candidate.is_dir():
                    return candidate.resolve()
            except OSError:
                continue
    return None


def game_saves():
    override = os.environ.get(GAME_SAVES_ENV, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    root = detect_game_root()
    return None if root is None else root / "saves"


def validate_backup_root(value):
    path = Path(value).expanduser().resolve()
    root = detect_game_root()
    if root is not None:
        root = root.resolve()
        if path == root or root in path.parents:
            raise ValueError("禁止向游戏安装目录写入备份")
    for candidate in (path, *path.parents):
        if candidate.exists() and not candidate.is_dir():
            raise ValueError(f"备份路径不是目录：{candidate}")
    return path
