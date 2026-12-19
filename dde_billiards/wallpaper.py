"""Find and load the current DDE wallpaper for the overlay backdrop."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap


def _uri_to_path(value: str) -> Path | None:
    if not value:
        return None
    value = value.strip()
    if value.startswith("file://"):
        parsed = urlsplit(value)
        if parsed.netloc not in ("", "localhost"):
            return None
        path = unquote(parsed.path)
        return Path(path) if path else None
    if value.startswith("/"):
        return Path(value)
    return None


def _dde_wallpaper_uri(screen_name: str) -> str:
    try:
        from PyQt6.QtDBus import QDBusConnection, QDBusMessage
    except ImportError:
        return ""
    connection = QDBusConnection.sessionBus()
    if not connection.isConnected():
        return ""
    service = "org.deepin.dde.Appearance1"
    path = "/org/deepin/dde/Appearance1"
    interface = "org.deepin.dde.Appearance1"
    for method, args in (
        ("GetCurrentWorkspaceBackgroundForMonitor", [screen_name]),
        ("GetCurrentWorkspaceBackgroundForMonitor", ["HDMI-1"]),
        ("GetCurrentWorkspaceBackground", []),
    ):
        try:
            message = QDBusMessage.createMethodCall(service, path, interface, method)
            if args:
                message.setArguments(args)
            reply = connection.call(message)
            if reply.type() == QDBusMessage.MessageType.ReplyMessage and reply.arguments():
                value = reply.arguments()[0]
                if isinstance(value, str) and value:
                    return value
        except Exception:
            continue
    return ""


def _gsettings_wallpaper_uri() -> str:
    for schema, key in (
        ("org.gnome.desktop.background", "picture-uri"),
        ("com.deepin.dde.appearance", "background"),
    ):
        try:
            result = subprocess.run(
                ["gsettings", "get", schema, key],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            value = result.stdout.strip().strip("'\"")
            if value:
                return value
        except (OSError, subprocess.SubprocessError):
            continue
    return ""


def _config_wallpaper_uri(screen_name: str = "") -> str:
    home = Path.home()
    config = home / ".config" / "dde-appearance" / "config.json"
    try:
        data = json.loads(config.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return ""
    if isinstance(data, dict):
        for key in ("Wallpaper", "wallpaper", "Background", "background"):
            value = data.get(key)
            if isinstance(value, str) and value:
                return value
    # Deepin 25 stores an array of wallpaper sets; each wallpaperInfo entry
    # has a "wpIndex" such as "1+HDMI-1" (index + current monitor name).
    candidates: list[str] = []
    preferred: list[str] = []

    def visit(node) -> None:
        if isinstance(node, dict):
            uri = node.get("uri")
            index = node.get("wpIndex", "")
            if isinstance(uri, str) and uri:
                candidates.append(uri)
                if screen_name and isinstance(index, str) and screen_name in index:
                    preferred.append(uri)
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(data)
    if preferred:
        return preferred[0]
    return candidates[0] if candidates else ""


def find_wallpaper_path(screen_name: str) -> Path | None:
    candidates = [
        _dde_wallpaper_uri(screen_name),
        _config_wallpaper_uri(screen_name),
        _gsettings_wallpaper_uri(),
        "file:///usr/share/wallpapers/deepin/nirvana-wallpaper-light.jpg",
        "file:///usr/share/backgrounds/default_background.jpg",
    ]
    seen = set()
    for uri in candidates:
        if not uri or uri in seen:
            continue
        seen.add(uri)
        path = _uri_to_path(uri)
        if path is not None and path.is_file():
            return path
    return None


def load_wallpaper(
    screen_name: str,
    width: int,
    height: int,
    dpr: float,
) -> QPixmap | None:
    """Return the wallpaper cover-scaled to the overlay's physical pixels."""
    path = find_wallpaper_path(screen_name)
    if path is None:
        return None
    source = QPixmap(str(path))
    if source.isNull():
        return None
    target_w = max(1, round(width * dpr))
    target_h = max(1, round(height * dpr))
    scaled = source.scaled(
        target_w,
        target_h,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    if scaled.width() == target_w and scaled.height() == target_h:
        return scaled
    x = max(0, (scaled.width() - target_w) // 2)
    y = max(0, (scaled.height() - target_h) // 2)
    return scaled.copy(x, y, target_w, target_h)


__all__ = ["find_wallpaper_path", "load_wallpaper"]
