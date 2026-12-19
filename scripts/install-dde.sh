#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_FILE="$APPS_DIR/desktop-icon-billiards-dde.desktop"

if ! python3 -c "import PyQt6.QtWidgets" >/dev/null 2>&1; then
    echo "缺少 PyQt6，请先安装：sudo apt install python3-pyqt6" >&2
    exit 1
fi

chmod +x "$ROOT/run-dde.sh"
mkdir -p "$APPS_DIR"

cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=桌面图标台球（DDE）
Comment=把 DDE 桌面软件图标变成台球
Exec="$ROOT/run-dde.sh"
Icon=$ROOT/assets/desktop-icon-billiards.png
Terminal=false
Categories=Game;SportsGame;
StartupNotify=false
EOF

update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
echo "已安装 DDE 启动器：$DESKTOP_FILE"
echo "可在启动器中搜索「桌面图标台球」或运行：$ROOT/run-dde.sh"
