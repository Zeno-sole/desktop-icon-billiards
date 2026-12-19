"""Resolve DDE desktop item artwork to high-resolution Qt pixmaps.

DDE desktop icons mostly come from the active icon theme (``bloom`` on
UOS/Deepin 25), with application-specific absolute icon paths in some
``.desktop`` files.  This module follows the same sources and keeps a useful
fallback for files, launchers whose icon is missing and unusual desktop items.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from PyQt6.QtCore import QFileInfo, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPixmap
from PyQt6.QtWidgets import QFileIconProvider

from .layout import DesktopItem

_ICON_ROOTS = (
    "~/.local/share/icons",
    "~/.icons",
    "/usr/share/icons",
    "/usr/local/share/icons",
    "/var/lib/linglong/entries/share/icons",
)

_PALETTE = (
    "#e0b32f",
    "#2f73c9",
    "#c94d49",
    "#7e55a8",
    "#d57a2a",
    "#31955c",
    "#8b4b35",
    "#3b4650",
)


def detect_icon_theme() -> str:
    """Ask DDE for its current icon theme, falling back gracefully."""
    try:
        result = subprocess.run(
            ["gsettings", "get", "com.deepin.dde.appearance", "icon-theme"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        theme = result.stdout.strip().strip("'\"").strip()
        if theme:
            return theme
    except (OSError, subprocess.SubprocessError):
        pass
    current = QIcon.themeName().strip()
    return current or "hicolor"


def configure_icon_theme() -> str:
    theme = detect_icon_theme()
    QIcon.setThemeName(theme)
    return theme


def _numeric_resolution(path: Path) -> int:
    for part in reversed(path.parts[:-1]):
        digits = ""
        for char in part:
            if char.isdigit():
                digits += char
            elif digits:
                break
        if digits:
            try:
                return int(digits)
            except ValueError:
                pass
    return 0


class IconResolver:
    """Find the best icon for a desktop item and cache the final pixmap."""

    def __init__(self):
        self.theme = configure_icon_theme()
        self._provider = QFileIconProvider()
        self._cache: dict[tuple[str, int], QPixmap] = {}
        self._file_cache: dict[str, Path | None] = {}

    def pixmap(self, item: DesktopItem, pixel_size: int = 192, index: int = 0) -> QPixmap:
        key = (str(item.path), int(pixel_size))
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        pixmap = self._resolve(item, int(pixel_size))
        if pixmap.isNull() or pixmap.width() < 2:
            pixmap = self._fallback(item.display_name or item.filename, pixel_size, index)
        self._cache[key] = pixmap
        return pixmap

    # -- resolution chain --------------------------------------------------
    def _resolve(self, item: DesktopItem, size: int) -> QPixmap:
        icon_name = item.icon_name.strip() if item.icon_name else ""
        if item.is_desktop_file:
            if icon_name:
                icon_path = Path(icon_name).expanduser()
                if icon_path.is_absolute() and icon_path.exists():
                    pixmap = self._from_path(icon_path, size)
                    if not pixmap.isNull():
                        return pixmap
                    pixmap = self._from_theme_name(icon_path.name, size)
                    if not pixmap.isNull():
                        return pixmap
                else:
                    pixmap = self._from_theme_name(icon_name, size)
                    if not pixmap.isNull():
                        return pixmap
            # Launchers without a usable icon: let the platform decide, then
            # fall back to a generic application icon.
            pixmap = self._from_file_provider(item.path, size)
            if not pixmap.isNull():
                return pixmap
            return self._from_theme_name("application-x-executable", size)

        pixmap = self._from_file_provider(item.path, size)
        if not pixmap.isNull():
            return pixmap
        if item.is_dir:
            pixmap = self._from_theme_name("folder", size)
            if not pixmap.isNull():
                return pixmap
        return QPixmap()

    def _from_path(self, path: Path, size: int) -> QPixmap:
        pixmap = QPixmap(str(path))
        if not pixmap.isNull():
            if pixmap.width() != size or pixmap.height() != size:
                pixmap = pixmap.scaled(
                    size,
                    size,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            return pixmap
        return self._from_icon(QIcon(str(path)), size)

    def _from_icon(self, icon: QIcon, size: int) -> QPixmap:
        if icon.isNull():
            return QPixmap()
        pixmap = icon.pixmap(QSize(size, size))
        if pixmap.isNull():
            return pixmap
        if pixmap.width() != size or pixmap.height() != size:
            pixmap = pixmap.scaled(
                size,
                size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        return pixmap

    def _from_theme_name(self, name: str, size: int) -> QPixmap:
        candidates = [name]
        path = Path(name)
        if path.suffix.lower() in (".png", ".svg", ".svgz", ".ico", ".xpm"):
            candidates.append(path.stem)
        for candidate in dict.fromkeys(candidates):
            pixmap = self._from_icon(QIcon.fromTheme(candidate), size)
            if not pixmap.isNull():
                return pixmap
        # Qt's theme lookup only covers index.theme entries.  Some installed
        # apps (e.g. hicolor-only packages) ship an icon file without an entry,
        # so search the standard roots for that exact basename before giving up.
        found = self._find_icon_file(path.stem if path.suffix.lower() in (".png", ".svg", ".svgz", ".ico", ".xpm") else name)
        if found is not None:
            return self._from_path(found, size)
        return QPixmap()

    def _find_icon_file(self, name: str) -> Path | None:
        if name in self._file_cache:
            return self._file_cache[name]
        if not name or "/" in name or "\\" in name:
            self._file_cache[name] = None
            return None
        roots = []
        for raw in _ICON_ROOTS:
            root = Path(raw).expanduser()
            if root.is_dir():
                roots.append(root)
        matches: list[Path] = []
        for root in roots:
            for pattern in (
                f"*/apps/{name}.png",
                f"*/apps/{name}.svg",
                f"*/apps/{name}.ico",
                f"*/*/apps/{name}.png",
                f"*/*/apps/{name}.svg",
                f"*/*/apps/{name}.ico",
                f"*/apps/*/{name}.png",
                f"*/apps/*/{name}.svg",
                f"*/{name}.png",
                f"*/{name}.svg",
                f"*/*/apps/{name}.xpm",
            ):
                try:
                    matches.extend(root.glob(pattern))
                except OSError:
                    continue
        # De-duplicate and prefer sharp PNG/SVG artwork around 256px.
        unique = list(dict.fromkeys(matches))

        def rank(path: Path):
            suffix = path.suffix.lower()
            extension = {".png": 3, ".svg": 3, ".ico": 2, ".xpm": 1}.get(suffix, 0)
            resolution = _numeric_resolution(path)
            distance = abs((resolution or 256) - 256)
            return (extension, -distance, resolution)

        best = max(unique, key=rank, default=None)
        self._file_cache[name] = best
        return best

    def _from_file_provider(self, path: Path, size: int) -> QPixmap:
        try:
            icon = self._provider.icon(QFileInfo(str(path)))
        except Exception:
            return QPixmap()
        return self._from_icon(icon, size)

    def _fallback(self, text: str, size: int, index: int) -> QPixmap:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = QColor(_PALETTE[index % len(_PALETTE)])
        gradient = QLinearGradient(0, 0, size, size)
        gradient.setColorAt(0.0, color.lighter(135))
        gradient.setColorAt(1.0, color.darker(145))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        margin = max(2, size // 16)
        painter.drawRoundedRect(margin, margin, size - 2 * margin, size - 2 * margin, size // 7, size // 7)
        painter.setPen(QColor(255, 255, 255, 238))
        font = QFont()
        font.setBold(True)
        font.setPixelSize(max(12, int(size * 0.52)))
        painter.setFont(font)
        label = (text.strip() or "?")[0].upper()
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, label)
        painter.end()
        return pixmap


__all__ = ["IconResolver", "configure_icon_theme", "detect_icon_theme"]
