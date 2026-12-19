"""Small, non-fatal diagnostic log for the DDE edition."""
from __future__ import annotations

import os
import time
from pathlib import Path

_MAX_BYTES = 512 * 1024


def log_path() -> Path:
    override = os.environ.get("DIB_DDE_LOG", "").strip()
    if override:
        return Path(override).expanduser()
    cache = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return cache / "desktop-icon-billiards-dde" / "diag.log"


def log(message: str) -> None:
    """Append a diagnostic line, never letting logging break the game."""
    if os.environ.get("DIB_DDE_VERBOSE", "").strip() in ("1", "true", "yes"):
        print(message, flush=True)
    path = log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > _MAX_BYTES:
            path.write_text("", encoding="utf-8")
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with path.open("a", encoding="utf-8") as stream:
            stream.write(f"[{stamp}] {message}\n")
    except OSError:
        pass
