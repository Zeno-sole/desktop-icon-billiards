"""Read the real DDE desktop layout and icon metadata.

DDE 25's canvas plugin stores every desktop icon's grid cell in
``~/.config/deepin/dde-desktop/dde-desktop.conf`` (the file consumed by
``ddplugin_canvas.DisplayConfig``): each section holds ``x_y=file:///...``
entries.  The visible geometry is derived with the same formula as DDE's
``CanvasViewPrivate::updateGridSize`` so the overlay starts from the icons'
actual positions.
"""
from __future__ import annotations

import configparser
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

# Mirrors dde-file-manager's ddplugin-canvas constants.
ICON_LEVEL_SIZES = (32, 48, 64, 96, 128)
GRID_MINI_MARGIN = 2
DOCK_RESERVE_WIDTH = 80
DOCK_RESERVE_HEIGHT = 80
ICON_SPACING = 2
TEXT_PADDING = 4
TEXT_LINES = 2

MIN_BALLS = 15
MAX_BALLS = 45

_GRID_KEY = re.compile(r"^(\d+)_(\d+)$")
_SECTION_NAME = re.compile(r"^Screen_\d+$")


class DesktopLayoutError(RuntimeError):
    """The DDE desktop layout could not be read."""


@dataclass(frozen=True)
class DesktopItem:
    """One real desktop item as DDE lays it out in its grid."""

    path: Path
    url: str
    grid_x: int
    grid_y: int
    display_name: str
    icon_name: str = ""
    is_dir: bool = False
    is_desktop_file: bool = False

    @property
    def filename(self) -> str:
        return self.path.name


@dataclass(frozen=True)
class GridMetrics:
    """DDE canvas grid geometry in logical pixels."""

    width: int
    height: int
    icon_size: int
    text_line_height: int
    item_width: int
    item_height: int
    column_count: int
    row_count: int
    grid_width: int
    grid_height: int
    grid_margin_h: int
    grid_margin_v: int
    view_margin_h: int
    view_margin_v: int

    def icon_center(self, grid_x: int, grid_y: int) -> tuple[float, float]:
        """Return the logical icon centre, matching DDE's iconRect()."""
        x = self.view_margin_h + grid_x * self.grid_width + self.grid_margin_h + self.item_width / 2
        y = self.view_margin_v + grid_y * self.grid_height + self.grid_margin_v + self.icon_size / 2
        return float(x), float(y)


def default_config_path(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    config_home = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(config_home) / "deepin" / "dde-desktop" / "dde-desktop.conf"


def default_desktop_dir(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    home = Path(env.get("HOME") or Path.home())
    # XDG_DESKTOP_DIR from user-dirs.dirs, when present.
    dirs = home / ".config" / "user-dirs.dirs"
    try:
        for line in dirs.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("XDG_DESKTOP_DIR="):
                value = line.split("=", 1)[1].strip().strip('"')
                value = value.replace("$HOME", str(home))
                if value:
                    return Path(value)
    except OSError:
        pass
    return home / "Desktop"


def icon_size_for_level(level: int) -> int:
    try:
        index = max(0, min(len(ICON_LEVEL_SIZES) - 1, int(level)))
    except (TypeError, ValueError):
        index = 1
    return ICON_LEVEL_SIZES[index]


def compute_grid_metrics(
    width: int,
    height: int,
    *,
    icon_size: int = 48,
    text_line_height: int = 21,
) -> GridMetrics:
    """Reproduce DDE's CanvasViewPrivate::updateGridSize geometry.

    ``width``/``height`` are the logical available-geometry size of the DDE
    desktop view.  ``text_line_height`` is the ceiling of QFontMetricsF height
    for the DDE UI font (Source Han Sans SC 10.5pt gives 20.265625 -> 21).
    """
    width, height = int(width), int(height)
    if width < 1 or height < 1:
        raise ValueError("viewport size must be positive")
    icon_size = max(8, int(icon_size))
    text_line_height = max(1, int(text_line_height))

    item_width = icon_size * 17 // 10
    item_height = (
        icon_size
        + ICON_SPACING
        + TEXT_PADDING
        + TEXT_LINES * text_line_height
        + TEXT_PADDING
    )

    mini_grid_width = item_width + 2 * GRID_MINI_MARGIN
    column_count = (width - DOCK_RESERVE_WIDTH) // mini_grid_width
    if column_count < 1:
        column_count = 1
        grid_width = width
    else:
        grid_width = max(1, width // column_count)

    mini_grid_height = item_height + 2 * GRID_MINI_MARGIN
    row_count = (height - DOCK_RESERVE_HEIGHT) // mini_grid_height
    if row_count < 1:
        row_count = 1
        grid_height = height
    else:
        grid_height = max(1, height // row_count)

    grid_margin_h = max(0, (grid_width - item_width) // 2)
    grid_margin_v = max(0, (grid_height - item_height) // 2)
    view_margin_h = max(0, (width - grid_width * column_count) // 2)
    view_margin_v = max(0, (height - grid_height * row_count) // 2)

    return GridMetrics(
        width=width,
        height=height,
        icon_size=icon_size,
        text_line_height=text_line_height,
        item_width=item_width,
        item_height=item_height,
        column_count=column_count,
        row_count=row_count,
        grid_width=grid_width,
        grid_height=grid_height,
        grid_margin_h=grid_margin_h,
        grid_margin_v=grid_margin_v,
        view_margin_h=view_margin_h,
        view_margin_v=view_margin_v,
    )


def _unescape(value: str) -> str:
    return (
        value.replace("\\s", " ")
        .replace("\\n", "\n")
        .replace("\\t", "\t")
        .replace("\\r", "\r")
        .replace("\\\\", "\\")
    )


def read_desktop_file(path: Path) -> tuple[str, str, bool]:
    """Return ``(display_name, icon_name, hidden)`` from a .desktop file."""
    name = ""
    localized = ""
    icon = ""
    hidden = False
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return path.stem, "", False
    in_entry = False
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_entry = line == "[Desktop Entry]"
            continue
        if not in_entry or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key == "Name":
            name = _unescape(value)
        elif key in ("Name[zh_CN]", "Name[zh_Hans]", "Name[zh]"):
            localized = _unescape(value)
        elif key == "Icon":
            icon = value
        elif key == "Hidden":
            hidden = value.lower() == "true"
    return localized or name or path.stem, icon, hidden


def _url_to_path(value: str) -> tuple[Path, str] | None:
    value = value.strip()
    if not value:
        return None
    parsed = urlsplit(value)
    if parsed.scheme == "file":
        if parsed.netloc not in ("", "localhost"):
            return None
        raw_path = unquote(parsed.path)
        if not raw_path:
            return None
        return Path(raw_path), value
    if parsed.scheme == "" and value.startswith("/"):
        return Path(value), Path(value).as_uri()
    # desktop:// URLs point at DDE's virtual system icons (computer/trash);
    # this desktop does not show them, so they are not game balls.
    return None


def _item_from_path(path: Path, url: str, grid_x: int, grid_y: int) -> DesktopItem | None:
    if not path.exists():
        return None
    is_dir = path.is_dir()
    is_desktop_file = path.suffix.lower() == ".desktop" and path.is_file()
    display_name = path.name
    icon_name = ""
    if is_desktop_file:
        display_name, icon_name, hidden = read_desktop_file(path)
        if hidden:
            return None
    elif is_dir:
        display_name = path.name
    return DesktopItem(
        path=path,
        url=url,
        grid_x=int(grid_x),
        grid_y=int(grid_y),
        display_name=display_name or path.stem,
        icon_name=icon_name,
        is_dir=is_dir,
        is_desktop_file=is_desktop_file,
    )


def _read_ini(path: Path) -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser(
        interpolation=None,
        strict=False,
        delimiters=("=",),
        allow_no_value=True,
        empty_lines_in_values=False,
    )
    parser.optionxform = str  # type: ignore[assignment]
    with path.open("r", encoding="utf-8-sig", errors="ignore") as stream:
        parser.read_file(stream, source=str(path))
    return parser


def _section_grid_keys(parser: configparser.RawConfigParser, section: str) -> list[tuple[int, int, str]]:
    rows: list[tuple[int, int, str]] = []
    if not parser.has_section(section):
        return rows
    for key, value in parser.items(section):
        match = _GRID_KEY.match(str(key).strip())
        if not match or value is None:
            continue
        rows.append((int(match.group(1)), int(match.group(2)), str(value).strip()))
    # DDE's sequence() fills columns top-to-bottom; this is also desktop order.
    rows.sort(key=lambda row: (row[0], row[1]))
    return rows


def _profile_sections(parser: configparser.RawConfigParser) -> list[str]:
    if not parser.has_section("Profile"):
        return []
    sections = []
    try:
        items = sorted(parser.items("Profile"), key=lambda pair: int(pair[0]))
    except (TypeError, ValueError):
        items = parser.items("Profile")
    for _, value in items:
        if value and value.strip():
            sections.append(value.strip())
    return sections


def choose_screen_section(
    parser: configparser.RawConfigParser,
    *,
    screen_count: int = 1,
    screen_index: int = 1,
) -> str | None:
    """Pick the DDE grid section belonging to the primary/selected screen."""
    screen_index = max(1, int(screen_index))
    if screen_count <= 1:
        candidates = ["SingleScreen", f"Screen_{screen_index}"]
    else:
        candidates = [f"Screen_{screen_index}"]
        candidates.extend(_profile_sections(parser))
        candidates.extend(["Screen_1", "SingleScreen"])
    seen = set()
    for name in candidates:
        if name in seen:
            continue
        seen.add(name)
        if _section_grid_keys(parser, name):
            return name
    return None


def read_screen_config(
    config_path: Path,
    *,
    screen_count: int = 1,
    screen_index: int = 1,
) -> tuple[list[RawGridEntry], str]:
    """Parse the DDE config; returns raw grid entries and the chosen group."""
    parser = _read_ini(config_path)
    group = choose_screen_section(parser, screen_count=screen_count, screen_index=screen_index)
    if not group:
        return [], ""
    rows = _section_grid_keys(parser, group)
    entries = [RawGridEntry(grid_x=x, grid_y=y, url=value) for x, y, value in rows]
    return entries, group


@dataclass(frozen=True)
class RawGridEntry:
    grid_x: int
    grid_y: int
    url: str


def desktop_icon_level(config_path: Path | None = None) -> int:
    """Icon level if DDE saved one in its canvas config, otherwise 1 (48px)."""
    path = config_path or default_config_path()
    try:
        parser = _read_ini(path)
        if parser.has_option("GeneralConfig", "IconLevel"):
            text = parser.get("GeneralConfig", "IconLevel")
            return max(0, min(len(ICON_LEVEL_SIZES) - 1, int(text)))
    except (OSError, ValueError, configparser.Error):
        pass
    return 1


def _scan_desktop_directory(desktop_dir: Path, metrics: GridMetrics | None) -> list[DesktopItem]:
    if not desktop_dir.is_dir():
        raise DesktopLayoutError(f"未找到 DDE 桌面目录：{desktop_dir}")
    try:
        paths = sorted(
            (p for p in desktop_dir.iterdir() if not p.name.startswith(".")),
            key=lambda p: p.name.casefold(),
        )
    except OSError as error:
        raise DesktopLayoutError(f"无法读取 DDE 桌面目录：{error}") from error
    items: list[DesktopItem] = []
    for index, path in enumerate(paths):
        if metrics is not None and metrics.row_count > 0:
            grid_x, grid_y = divmod(index, metrics.row_count)
        else:
            grid_x, grid_y = 0, index
        item = _item_from_path(path, path.as_uri(), grid_x, grid_y)
        if item is not None:
            items.append(item)
    return items


def load_desktop_items(
    config_path: Path | None = None,
    *,
    screen_count: int = 1,
    screen_index: int = 1,
    desktop_dir: Path | None = None,
    metrics: GridMetrics | None = None,
) -> tuple[list[DesktopItem], str]:
    """Load the visible desktop icons in DDE desktop order.

    The DDE layout config is authoritative.  If it is missing or contains no
    usable entries (for example in a fresh profile before the canvas saved),
    fall back to enumerating the desktop directory in the same grid packing
    order and report that through the returned source description.
    """
    config_path = Path(config_path) if config_path is not None else default_config_path()
    desktop_dir = Path(desktop_dir) if desktop_dir is not None else default_desktop_dir()

    raw_entries: list[RawGridEntry] = []
    group = ""
    if config_path.is_file():
        try:
            raw_entries, group = read_screen_config(
                config_path, screen_count=screen_count, screen_index=screen_index
            )
        except (OSError, configparser.Error) as error:
            raise DesktopLayoutError(f"无法解析 DDE 桌面布局配置 {config_path}：{error}") from error

    items: list[DesktopItem] = []
    for entry in raw_entries:
        converted = _url_to_path(entry.url)
        if converted is None:
            continue
        path, url = converted
        item = _item_from_path(path, url, entry.grid_x, entry.grid_y)
        if item is not None:
            items.append(item)
    if items:
        return items, f"{config_path} [{group}]"

    fallback = _scan_desktop_directory(desktop_dir, metrics)
    if not fallback:
        raise DesktopLayoutError(
            "没有读取到桌面图标。请确认 DDE 桌面图标已显示，且桌面上有应用或文件。"
        )
    return fallback, f"{desktop_dir} (目录扫描回退)"


def item_tier(item: DesktopItem) -> int:
    """0 = application/shortcut/executable, 1 = ordinary file, 2 = folder."""
    if item.is_desktop_file:
        return 0
    if item.is_dir:
        return 2
    try:
        if os.access(item.path, os.X_OK):
            return 0
    except OSError:
        pass
    return 1


def choose_balls(
    items: list[DesktopItem],
    *,
    minimum: int = MIN_BALLS,
    maximum: int = MAX_BALLS,
) -> tuple[list[DesktopItem], int, int, str]:
    """Trim crowded desktops and clone sparse ones, as the original game does.

    Returns ``(balls, real_count, padded_count, summary)``.  ``balls`` keeps
    desktop order for the real icons; cloned icons are appended.
    """
    if not items:
        raise ValueError("desktop has no icons")
    order = sorted(range(len(items)), key=lambda index: (item_tier(items[index]), index))
    chosen = sorted(order[:maximum])
    real = [items[index] for index in chosen]
    balls = list(real)
    padded = max(0, minimum - len(real))
    for offset in range(padded):
        balls.append(real[offset % len(real)])
    if padded:
        summary = f"桌面 {len(items)} 个图标，复制补足 {len(balls)} 颗"
    elif len(items) > len(real):
        summary = f"桌面 {len(items)} 个图标，取其中 {len(real)} 颗（优先应用与程序）"
    else:
        summary = f"桌面 {len(items)} 个图标，共 {len(balls)} 颗"
    return balls, len(real), padded, summary


def format_duration(milliseconds: int) -> str:
    seconds = max(0, int(milliseconds) // 1000)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


__all__ = [
    "DesktopItem",
    "DesktopLayoutError",
    "GridMetrics",
    "MIN_BALLS",
    "MAX_BALLS",
    "RawGridEntry",
    "choose_balls",
    "choose_screen_section",
    "compute_grid_metrics",
    "default_config_path",
    "default_desktop_dir",
    "desktop_icon_level",
    "format_duration",
    "icon_size_for_level",
    "item_tier",
    "load_desktop_items",
    "read_desktop_file",
    "read_screen_config",
]
