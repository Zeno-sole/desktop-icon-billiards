"""DDE/Linux edition of Desktop Icon Billiards (PyQt6 overlay game)."""
from __future__ import annotations

import argparse
import math
import os
import signal
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QDir, QLockFile, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QFontMetricsF,
    QIcon,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QApplication, QMessageBox, QWidget

from . import __version__, diag
from .art import BALL_COLORS, build_ball_sprite, build_scene, build_white_sprite
from .control import TablePointer, charge_state
from .icons import IconResolver
from .layout import (
    DesktopItem,
    DesktopLayoutError,
    GridMetrics,
    choose_balls,
    compute_grid_metrics,
    desktop_icon_level,
    format_duration,
    icon_size_for_level,
    load_desktop_items,
)
from .physics import BilliardsMotion
from .wallpaper import load_wallpaper

APP_NAME = "桌面图标台球"
WINDOW_TITLE = f"{APP_NAME} · DDE {__version__}"
INTRO_DURATION = 1.25
INTRO_STAGGER = 0.025
RESULT_DELAY = 0.56  # let the final icon finish sinking before the card appears


@dataclass
class ButtonSlot:
    key: str
    rect: QRectF


def _ease_smootherstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * t * (10.0 + t * (-15.0 + 6.0 * t))


class DdeBilliardsWindow(QWidget):
    """Opaque work-area overlay that never changes the real desktop."""

    def __init__(
        self,
        screen,
        *,
        config_path: Path | None = None,
        desktop_dir: Path | None = None,
        auto_exit: float = 0.0,
        screenshot_path: Path | None = None,
    ):
        super().__init__()
        self.screen = screen
        self.avail_geometry = screen.availableGeometry()
        self.work_w = max(1, self.avail_geometry.width())
        self.work_h = max(1, self.avail_geometry.height())
        self.dpr = max(1.0, float(screen.devicePixelRatio()))
        self.screen_name = screen.name()
        self.auto_exit = max(0.0, float(auto_exit))
        self.screenshot_path = screenshot_path

        self.setWindowTitle(WINDOW_TITLE)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(self.work_w, self.work_h)
        self.setGeometry(self.avail_geometry)
        icon_path = Path(__file__).resolve().parent.parent / "assets" / "desktop-icon-billiards.png"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))

        # UI fonts and the exact DDE grid metrics for this desktop session.
        self.ui_font = QFont(QApplication.font())
        self.line_height = math.ceil(QFontMetricsF(self.ui_font).height())
        icon_level = desktop_icon_level(config_path)
        icon_size = icon_size_for_level(icon_level)
        self.metrics: GridMetrics = compute_grid_metrics(
            self.work_w,
            self.work_h,
            icon_size=icon_size,
            text_line_height=self.line_height,
        )
        self.items, self.layout_source = load_desktop_items(
            config_path,
            screen_count=len(QApplication.screens()),
            screen_index=1,
            desktop_dir=desktop_dir,
            metrics=self.metrics,
        )
        self.balls, self.real_count, self.padded, self.ball_summary = choose_balls(self.items)
        self.table = BilliardsMotion((0.0, 0.0, float(self.work_w), float(self.work_h)), len(self.balls))

        # Load icon artwork and build glossy billiard ball sprites once.
        self.icon_resolver = IconResolver()
        icon_px = max(128, round(96 * self.dpr))
        self.ball_sprites: list[QPixmap] = []
        for index, item in enumerate(self.balls):
            artwork = self.icon_resolver.pixmap(item, icon_px, index)
            self.ball_sprites.append(
                build_ball_sprite(
                    artwork,
                    self.table.radius,
                    self.dpr,
                    BALL_COLORS[index % len(BALL_COLORS)],
                )
            )
        self.white_sprite = build_white_sprite(self.table.white_radius, self.dpr)
        wallpaper = load_wallpaper(self.screen_name, self.work_w, self.work_h, self.dpr)
        self.scene = build_scene(self.work_w, self.work_h, self.dpr, wallpaper, self.table)

        # Actual desktop centres for the rack-building intro animation.
        self.start_positions = [
            self.metrics.icon_center(item.grid_x, item.grid_y) for item in self.balls
        ]

        # Fonts used by the custom-painted toolbar and result card.
        self.brand_font = self._font(11.5, bold=True)
        self.badge_font = self._font(7.2, bold=True)
        self.stat_label_font = self._font(9.0)
        self.stat_value_font = self._font(10.0, bold=True)
        self.button_font = self._font(9.8, bold=False)
        self.button_bold_font = self._font(9.8, bold=True)
        self.hint_font = self._font(9.5)
        self.result_title_font = self._font(29.0, bold=True)
        self.result_sub_font = self._font(9.8)
        self.result_big_font = self._font(36.0, bold=True)
        self.result_stat_label_font = self._font(8.8)
        self.result_stat_value_font = self._font(13.0, bold=True)

        self.pointer = TablePointer()
        self.guide_enabled = True
        self.intro_active = True
        self.intro_started: float | None = None
        self.last_tick = 0.0
        self.result_visible = False
        self.hover_button: str | None = None
        self.pressed_button: str | None = None
        self.mouse_pos = QPointF(-1, -1)
        self._finish_logged = False
        self._result_logged = False
        self._last_state = self.table.state
        self._last_display_check = 0.0
        self._shown_once = False
        self.toolbar_rect = QRectF()
        self.toolbar_buttons: list[ButtonSlot] = []
        self.result_panel_rect = QRectF()
        self.result_buttons: list[ButtonSlot] = []
        self._brand_rect = QRectF()
        self._badge_rect = QRectF()
        self._separator_x: float | None = None
        self._stat_rects: dict[str, QRectF] = {}
        self._layout_toolbar()

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)

        diag.log(
            f"startup version={__version__} screen={self.screen_name} "
            f"work={self.work_w}x{self.work_h} dpr={self.dpr:.2f} "
            f"metrics=grid:{self.metrics.grid_width}x{self.metrics.grid_height} "
            f"cols={self.metrics.column_count} rows={self.metrics.row_count} "
            f"icon={self.metrics.icon_size}"
        )
        diag.log(
            f"desktop source={self.layout_source} items={len(self.items)} "
            f"balls={len(self.balls)} real={self.real_count} padded={self.padded} "
            f"summary={self.ball_summary} theme={self.icon_resolver.theme}"
        )
        diag.log(
            "table bounds={} pockets={} icon_radius={:.1f} white_radius={:.1f}".format(
                tuple(round(value, 1) for value in self.table.bounds),
                tuple((round(x, 1), round(y, 1)) for x, y in self.table.pockets),
                self.table.radius,
                self.table.white_radius,
            )
        )
        if wallpaper is None:
            diag.log("wallpaper not found; using generated backdrop")

        if self.auto_exit > 0:
            QTimer.singleShot(int(self.auto_exit * 1000), self._auto_finish)

    def _font(self, point_size: float, *, bold: bool = False) -> QFont:
        font = QFont(self.ui_font)
        font.setPointSizeF(point_size)
        font.setBold(bold)
        return font

    # -- window lifecycle --------------------------------------------------
    def showEvent(self, event):  # noqa: N802 (Qt API)
        super().showEvent(event)
        if not self._shown_once:
            self._shown_once = True
            now = time.perf_counter()
            self.intro_started = now
            self.last_tick = now
            self._last_display_check = time.monotonic()
            self.timer.start()
            QTimer.singleShot(0, self._focus_overlay)

    def _focus_overlay(self) -> None:
        self.setGeometry(self.avail_geometry)
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def _auto_finish(self) -> None:
        if self.screenshot_path is not None:
            try:
                self.screenshot_path.parent.mkdir(parents=True, exist_ok=True)
                if self.grab().save(str(self.screenshot_path)):
                    diag.log(f"screenshot saved: {self.screenshot_path}")
                else:
                    diag.log(f"screenshot failed: {self.screenshot_path}")
            except OSError as error:
                diag.log(f"screenshot failed: {error}")
        self.close()

    def closeEvent(self, event):  # noqa: N802
        self.timer.stop()
        diag.log(f"closing; desktop untouched; round={self.table.round_serial}")
        super().closeEvent(event)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._layout_toolbar()
        if self.result_visible:
            self._layout_result()

    # -- toolbar and result geometry --------------------------------------
    def _toolbar_segments(self) -> list[tuple[str, float]]:
        fm_brand = QFontMetrics(self.brand_font)
        fm_badge = QFontMetrics(self.badge_font)
        fm_label = QFontMetrics(self.stat_label_font)
        fm_value = QFontMetrics(self.stat_value_font)
        fm_button = QFontMetrics(self.button_font)

        badge_w = fm_badge.horizontalAdvance("DDE") + 12
        brand_w = fm_brand.horizontalAdvance("桌面图标台球") + 8 + badge_w + 8
        time_w = fm_label.horizontalAdvance("用时") + 5 + fm_value.horizontalAdvance("00:00") + 8
        pocket_w = fm_label.horizontalAdvance("入袋") + 5 + fm_value.horizontalAdvance("00/00") + 8
        shots_w = fm_label.horizontalAdvance("击球") + 5 + fm_value.horizontalAdvance("000") + 8
        guide_w = fm_button.horizontalAdvance("辅助线 开") + 26
        restart_w = fm_button.horizontalAdvance("重新开始") + 24
        quit_w = fm_button.horizontalAdvance("退出") + 24
        return [
            ("brand", brand_w),
            ("separator", 12.0),
            ("time", time_w),
            ("pocketed", pocket_w),
            ("shots", shots_w),
            ("guide", guide_w),
            ("restart", restart_w),
            ("quit", quit_w),
        ]

    def _layout_toolbar(self) -> None:
        segments = self._toolbar_segments()
        pad_left, pad_right, gap = 12.0, 12.0, 8.0
        available = max(200.0, self.width() - 20.0)
        # Drop secondary parts on narrow screens without touching primary controls.
        for drop in (["brand", "separator"], ["shots"], ["pocketed"]):
            while True:
                total = (
                    pad_left
                    + pad_right
                    + sum(width for _, width in segments)
                    + gap * max(0, len(segments) - 1)
                )
                if total <= available:
                    break
                remaining = [entry for entry in segments if entry[0] not in drop]
                if len(remaining) == len(segments):
                    break
                segments = remaining
        total = (
            pad_left
            + pad_right
            + sum(width for _, width in segments)
            + gap * max(0, len(segments) - 1)
        )
        bar_h = 48.0
        x = max(8.0, (self.width() - total) / 2.0)
        y = 12.0
        self.toolbar_rect = QRectF(x, y, total, bar_h)
        self.toolbar_buttons = []
        self._brand_rect = QRectF()
        self._badge_rect = QRectF()
        self._separator_x = None
        self._stat_rects = {}

        cursor = x + pad_left
        for key, width in segments:
            if key == "brand":
                self._brand_rect = QRectF(cursor, y, width, bar_h)
                fm_brand = QFontMetrics(self.brand_font)
                text_w = fm_brand.horizontalAdvance("桌面图标台球")
                fm_badge = QFontMetrics(self.badge_font)
                badge_w = fm_badge.horizontalAdvance("DDE") + 12
                self._badge_rect = QRectF(cursor + text_w + 8, y + 15, badge_w, 18)
            elif key == "separator":
                self._separator_x = cursor + width / 2.0
            elif key in ("time", "pocketed", "shots"):
                self._stat_rects[key] = QRectF(cursor, y, width, bar_h)
            else:
                self.toolbar_buttons.append(ButtonSlot(key, QRectF(cursor, y + 8, width, 32)))
            cursor += width + gap

    def _layout_result(self) -> None:
        panel_w = min(570.0, max(360.0, self.work_w - 32.0))
        panel_h = min(432.0, max(360.0, self.work_h - 32.0))
        x = (self.work_w - panel_w) / 2.0
        y = (self.work_h - panel_h) / 2.0
        self.result_panel_rect = QRectF(x, y, panel_w, panel_h)
        btn_w = min(192.0, (panel_w - 78.0) / 2.0)
        btn_h = 46.0
        btn_y = y + panel_h - 96.0
        gap = 16.0
        total = btn_w * 2 + gap
        start = (self.work_w - total) / 2.0
        self.result_buttons = [
            ButtonSlot("again", QRectF(start, btn_y, btn_w, btn_h)),
            ButtonSlot("result_quit", QRectF(start + btn_w + gap, btn_y, btn_w, btn_h)),
        ]

    def _button_at(self, pos: QPointF) -> str | None:
        if self.result_visible:
            if not self.result_buttons:
                self._layout_result()
            slots = self.result_buttons
        else:
            slots = self.toolbar_buttons
        for slot in slots:
            if slot.rect.contains(pos):
                return slot.key
        return None

    def _inside_table(self, x: float, y: float) -> bool:
        left, top, right, bottom = self.table.bounds
        return left <= x <= right and top <= y <= bottom

    # -- input -------------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent):  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        pos = event.position()
        self.mouse_pos = pos
        key = self._button_at(pos)
        if key is not None:
            self.pressed_button = key
            self.update()
            event.accept()
            return
        if self.result_visible:
            event.accept()
            return
        if self.intro_active or self.table.state == "finished":
            event.accept()
            return
        x, y = pos.x(), pos.y()
        if self.table.state == "ball_in_hand":
            if self._inside_table(x, y):
                self.table.place_white(x, y)
                self.update()
            event.accept()
            return
        if self.table.state == "ready" and self._inside_table(x, y):
            now = time.perf_counter()
            if self.pointer.begin(self.table, now, x, y):
                diag.log("charge started")
                self.update()
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent):  # noqa: N802
        pos = event.position()
        self.mouse_pos = pos
        previous_hover = self.hover_button
        self.hover_button = self._button_at(pos)
        if self.hover_button != previous_hover:
            self.update()
        on_button = self.hover_button is not None
        self.setCursor(
            Qt.CursorShape.ArrowCursor
            if on_button or self.result_visible
            else Qt.CursorShape.CrossCursor
        )
        if not self.intro_active and not self.result_visible:
            if self.table.state == "ready":
                self.table.aim_at(pos.x(), pos.y())
                self.update()
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent):  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        pos = event.position()
        self.mouse_pos = pos
        if self.pressed_button is not None:
            pressed = self.pressed_button
            self.pressed_button = None
            if self._button_at(pos) == pressed:
                self._activate_button(pressed)
            self.update()
            event.accept()
            return
        if self.pointer.held_since is not None:
            now = time.perf_counter()
            inside = self._inside_table(pos.x(), pos.y()) and not self.result_visible
            if inside:
                self.table.aim_at(pos.x(), pos.y())
            power = self.pointer.finish(self.table, now, shoot=inside and not self.intro_active)
            if self.table.state in ("stroke", "rolling"):
                diag.log(
                    f"shot round={self.table.round_serial} power={power:.3f} "
                    f"shots={self.table.shots}"
                )
            self.update()
        event.accept()

    def leaveEvent(self, event):  # noqa: N802
        if self.hover_button is not None:
            self.hover_button = None
            self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent):  # noqa: N802
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        if key == Qt.Key.Key_G and not self.result_visible:
            self.guide_enabled = not self.guide_enabled
            diag.log(f"guide {'on' if self.guide_enabled else 'off'}")
            self.update()
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.result_visible:
            self.restart_round()
            event.accept()
            return
        super().keyPressEvent(event)

    def _activate_button(self, key: str) -> None:
        if key == "again":
            self.restart_round()
        elif key in ("quit", "result_quit"):
            self.close()
        elif key == "restart":
            self.restart_round()
        elif key == "guide":
            self.guide_enabled = not self.guide_enabled
            diag.log(f"guide {'on' if self.guide_enabled else 'off'}")
            self.update()

    def restart_round(self) -> None:
        self.table.reset()
        self.pointer.cancel(self.table)
        self.intro_active = False
        self.result_visible = False
        self.pressed_button = None
        self.hover_button = None
        self._finish_logged = False
        self._result_logged = False
        self._last_state = self.table.state
        self._layout_toolbar()
        diag.log(f"restart round={self.table.round_serial} balls={self.table.icon_count}")
        self.update()

    # -- frame timer -------------------------------------------------------
    def _tick(self) -> None:
        now = time.perf_counter()
        dt = max(0.0, min(0.05, now - self.last_tick))
        self.last_tick = now

        wall = time.monotonic()
        if wall - self._last_display_check >= 0.5:
            self._last_display_check = wall
            current = self.screen.availableGeometry()
            if current != self.avail_geometry or abs(float(self.screen.devicePixelRatio()) - self.dpr) > 1e-6:
                diag.log("display geometry or scale changed; closing to leave desktop intact")
                self.close()
                return
            if self.geometry() != self.avail_geometry:
                self.setGeometry(self.avail_geometry)

        if self.intro_active:
            elapsed = 0.0 if self.intro_started is None else now - self.intro_started
            total = INTRO_DURATION + 6 * INTRO_STAGGER
            if elapsed >= total:
                self.intro_active = False
                self.pointer = TablePointer()
                self.last_tick = now
                diag.log(f"intro finished round={self.table.round_serial}; ready to aim")
                self.update()
            else:
                self.update()
            return

        active = False
        if self.pointer.held_since is not None:
            self.pointer.update(self.table, now)
            active = True
        self.table.step(dt, now)
        if self.table.state == "ready" and not self.result_visible:
            # Follow the physical cursor even when it has not moved recently,
            # e.g. right after a shot settles and the automatic aim resets.
            local = self.mapFromGlobal(QCursor.pos())
            self.mouse_pos = QPointF(local)
            if self._inside_table(local.x(), local.y()):
                self.table.aim_at(local.x(), local.y())

        state = self.table.state
        if state != self._last_state:
            diag.log(
                f"round={self.table.round_serial} state {self._last_state}->{state} "
                f"pocketed={self.table.pocketed_icons}/{self.table.icon_count} "
                f"shots={self.table.shots}"
            )
            self._last_state = state
            active = True

        if state == "finished":
            if not self._finish_logged:
                self._finish_logged = True
                diag.log(
                    f"finished round={self.table.round_serial} "
                    f"ms={self.table.play_ms} shots={self.table.shots} "
                    f"pocketed={self.table.pocketed_icons}/{self.table.icon_count}"
                )
                active = True
            if not self.result_visible and (
                self.table.finished_at is None
                or self.table.clock - self.table.finished_at >= RESULT_DELAY
            ):
                self.result_visible = True
                self.hover_button = None
                self.pressed_button = None
                self._layout_result()
                if not self._result_logged:
                    self._result_logged = True
                    diag.log(f"result card shown round={self.table.round_serial}")
                active = True

        if self._needs_repaint():
            active = True
        if active:
            self.update()

    def _needs_repaint(self) -> bool:
        if self.intro_active or self.result_visible and self.table.exits:
            return True
        if self.table.state in ("stroke", "rolling", "return_white"):
            return True
        if self.pointer.held_since is not None:
            return True
        if self.table.exits:
            return True
        for body in self.table.bodies:
            if body.impact > 0.004 or abs(body.vx) > 0.05 or abs(body.vy) > 0.05:
                return True
        return False

    # -- painting ----------------------------------------------------------
    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self._draw_scene(painter)

        if self.intro_active:
            self._draw_intro(painter)
        else:
            self._draw_balls(painter)
            if self.table.state == "ready" and self.guide_enabled:
                self._draw_guide(painter)
            if self.table.state in ("ready", "stroke"):
                self._draw_cue(painter)
            if self.pointer.held_since is not None and self.table.state == "ready":
                self._draw_charge(painter)
            self._draw_hints(painter)
        self._draw_toolbar(painter)
        if self.result_visible:
            self._draw_result(painter)
        painter.end()

    def _draw_scene(self, painter: QPainter) -> None:
        painter.drawPixmap(
            QRectF(0, 0, self.work_w, self.work_h),
            self.scene,
            QRectF(self.scene.rect()),
        )

    def _draw_ball(
        self,
        painter: QPainter,
        x: float,
        y: float,
        radius: float,
        sprite: QPixmap,
        *,
        angle: float = 0.0,
        alpha: float = 1.0,
        scale: float = 1.0,
        shadow: bool = True,
    ) -> None:
        if alpha <= 0.01 or scale <= 0.02:
            return
        if shadow:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 48))
            painter.drawEllipse(
                QPointF(x + radius * 0.10, y + radius * 0.16),
                radius * 0.94,
                radius * 0.60,
            )
            painter.setBrush(QColor(0, 0, 0, 34))
            painter.drawEllipse(
                QPointF(x + radius * 0.04, y + radius * 0.08),
                radius * 0.70,
                radius * 0.42,
            )
        painter.save()
        painter.translate(x, y)
        if angle:
            painter.rotate(angle)
        if scale != 1.0:
            painter.scale(scale, scale)
        if alpha < 1.0:
            painter.setOpacity(max(0.0, min(1.0, alpha)))
        logical_w = sprite.width() / self.dpr
        logical_h = sprite.height() / self.dpr
        painter.drawPixmap(
            QRectF(-logical_w / 2.0, -logical_h / 2.0, logical_w, logical_h),
            sprite,
            QRectF(sprite.rect()),
        )
        painter.restore()

    def _intro_position(self, index: int) -> tuple[float, float]:
        if self.intro_started is None:
            return self.start_positions[index]
        elapsed = max(0.0, time.perf_counter() - self.intro_started)
        t = (elapsed - (index % 7) * INTRO_STAGGER) / INTRO_DURATION
        ease = _ease_smootherstep(t)
        body = self.table.icons[index]
        sx, sy = self.start_positions[index]
        tx, ty = body.x, body.y
        dx, dy = tx - sx, ty - sy
        distance = max(1.0, math.hypot(dx, dy))
        arc = math.sin(math.pi * max(0.0, min(1.0, t))) ** 2 * min(65.0, distance * 0.10)
        if index % 2:
            arc = -arc
        x = sx + dx * ease - dy / distance * arc
        y = sy + dy * ease + dx / distance * arc
        return x, y

    def _draw_intro(self, painter: QPainter) -> None:
        for index, sprite in enumerate(self.ball_sprites):
            x, y = self._intro_position(index)
            self._draw_ball(painter, x, y, self.table.radius, sprite, shadow=True)
        if self.intro_started is not None:
            elapsed = max(0.0, time.perf_counter() - self.intro_started)
            alpha = max(0.0, min(1.0, (elapsed - 0.15) / 0.45))
            if alpha > 0.01:
                self._draw_ball(
                    painter,
                    self.table.white.x,
                    self.table.white.y,
                    self.table.white_radius,
                    self.white_sprite,
                    alpha=alpha,
                )

    def _draw_hints(self, painter: QPainter) -> None:
        if self.result_visible:
            return
        text = ""
        if self.table.state in ("return_white", "ball_in_hand"):
            text = "白球落袋 — 点击台面空位摆放白球"
        elif (
            self.table.state == "ready"
            and self.table.first_shot_at is None
            and self.pointer.held_since is None
        ):
            text = "移动鼠标瞄准  ·  按住左键蓄力  ·  松开击球"
        if not text:
            return
        font = self.hint_font
        fm = QFontMetrics(font)
        text_w = fm.horizontalAdvance(text)
        pill_w = text_w + 36
        pill_h = 34
        left, top, right, bottom = self.table.bounds
        x = (left + right - pill_w) / 2.0
        y = bottom - 58.0
        painter.save()
        painter.setPen(QPen(QColor(139, 233, 198, 55), 1.0))
        painter.setBrush(QColor(4, 17, 17, 150))
        painter.drawRoundedRect(QRectF(x, y, pill_w, pill_h), 17, 17)
        painter.setFont(font)
        painter.setPen(QColor(228, 246, 239, 228))
        painter.drawText(
            QRectF(x, y, pill_w, pill_h),
            Qt.AlignmentFlag.AlignCenter,
            text,
        )
        painter.restore()

    def _draw_balls(self, painter: QPainter) -> None:
        table = self.table
        for index, body in enumerate(table.icons, 1):
            sprite = self.ball_sprites[index - 1]
            if index in table.exits:
                visual = table.exit_visual(index)
                if visual is not None:
                    x, y, fade, scale, spin = visual
                    alpha = max(0.0, (1.0 - fade) ** 1.35)
                    self._draw_ball(
                        painter,
                        x,
                        y,
                        table.radius,
                        sprite,
                        angle=body.angle + spin,
                        alpha=alpha,
                        scale=scale,
                        shadow=fade < 0.5,
                    )
                continue
            if index in table.sunk:
                continue
            if body.impact > 0.012:
                level = max(0.0, min(1.0, body.impact / 0.23))
                painter.save()
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(190, 255, 232, round(35 + 145 * level)), 1.8))
                radius = table.radius * (1.06 + body.impact * 1.5)
                painter.drawEllipse(QPointF(body.x, body.y), radius, radius)
                painter.restore()
            self._draw_ball(
                painter,
                body.x,
                body.y,
                table.radius,
                sprite,
                angle=body.angle,
            )

        if not table.white_sunk:
            body = table.white
            self._draw_ball(
                painter,
                body.x,
                body.y,
                table.white_radius,
                self.white_sprite,
            )

    def _draw_guide(self, painter: QPainter) -> None:
        lines, circles = self.table.aim_preview()
        if not lines and not circles:
            return
        colors = {
            "incoming": QColor(240, 252, 247, 245),
            "white": QColor(150, 205, 255, 250),
            "target": QColor(108, 245, 183, 250),
        }
        casing = QColor(4, 14, 13, 195)
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for role, (cx, cy), radius in circles:
            core = colors.get(role, colors["incoming"])
            if role == "target":
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(core.red(), core.green(), core.blue(), 24))
                painter.drawEllipse(QPointF(cx, cy), radius, radius)
                painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(casing, 4.4))
            painter.drawEllipse(QPointF(cx, cy), radius, radius)
            accent = QColor(core)
            accent.setAlpha(150 if role == "ghost" else 130)
            painter.setPen(QPen(accent, 1.9))
            painter.drawEllipse(QPointF(cx, cy), radius, radius)

        for role, start, end in lines:
            core = colors.get(role, colors["incoming"])
            casing_pen = QPen(casing, 5.0, Qt.PenStyle.CustomDashLine)
            casing_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            casing_pen.setDashPattern([2.2, 1.6])
            painter.setPen(casing_pen)
            painter.drawLine(QPointF(*start), QPointF(*end))
            core_pen = QPen(core, 2.6, Qt.PenStyle.CustomDashLine)
            core_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            core_pen.setDashPattern([4.2, 3.0])
            painter.setPen(core_pen)
            painter.drawLine(QPointF(*start), QPointF(*end))
            # Small landing marker at the segment end.
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(casing, 3.4))
            painter.drawEllipse(QPointF(*end), 4.3, 4.3)
            painter.setPen(QPen(core, 1.9))
            painter.drawEllipse(QPointF(*end), 4.3, 4.3)
        painter.restore()

    def _draw_cue(self, painter: QPainter) -> None:
        cue = self.table.cue()
        if cue is None:
            return
        tip, tail = cue
        tip_pt, tail_pt = QPointF(*tip), QPointF(*tail)
        grip = QPointF(
            tail[0] + (tip[0] - tail[0]) * 0.37,
            tail[1] + (tip[1] - tail[1]) * 0.37,
        )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(49, 29, 17, 235), 6.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(tail_pt, tip_pt)
        painter.setPen(QPen(QColor(241, 197, 132, 255), 3.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(tail_pt, tip_pt)
        painter.setPen(QPen(QColor(111, 65, 35, 255), 5.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(tail_pt, grip)
        painter.setPen(QPen(QColor(179, 229, 241, 255), 4.0))
        painter.setBrush(QColor(225, 247, 252, 255))
        painter.drawEllipse(tip_pt, 2.9, 2.9)
        painter.restore()

    def _draw_charge(self, painter: QPainter) -> None:
        origin = self.pointer.charge_origin
        if origin is None:
            return
        percent = round(max(0.0, min(1.0, self.table.charge)) * 100.0)
        falling = self.pointer.charge_falling
        width, height = 160.0, 48.0
        gap = 18.0
        x = origin[0] + gap
        y = origin[1] + gap
        if x + width > self.work_w - 10:
            x = origin[0] - gap - width
        if y + height > self.work_h - 10:
            y = origin[1] - gap - height
        x = max(10.0, min(self.work_w - width - 10.0, x))
        y = max(10.0, min(self.work_h - height - 10.0, y))

        painter.save()
        painter.setPen(QPen(QColor(96, 148, 132, 220), 1.1))
        painter.setBrush(QColor(8, 20, 19, 244))
        painter.drawRoundedRect(QRectF(x, y, width, height), 12, 12)
        fm = QFontMetrics(self.stat_label_font)
        label_y = y + 8.0
        painter.setFont(self.stat_label_font)
        painter.setPen(QColor(215, 233, 226, 230))
        painter.drawText(QRectF(x + 12, label_y, 50, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "力度")
        painter.setFont(self.stat_value_font)
        painter.setPen(QColor(132, 242, 198, 255))
        painter.drawText(
            QRectF(x + width - 58, label_y, 46, 18),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{percent}%",
        )
        # Chevron shows whether the power is rising or falling.
        cx, cy = x + width - 72.0, label_y + 9.0
        direction = 1.0 if falling else -1.0
        path = QPainterPath()
        path.moveTo(cx - 4.0, cy - direction * 3.0)
        path.lineTo(cx, cy + direction * 3.0)
        path.lineTo(cx + 4.0, cy - direction * 3.0)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(132, 242, 198, 235), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)

        track = QRectF(x + 12, y + 30, width - 24, 7)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(34, 56, 51, 255))
        painter.drawRoundedRect(track, 3.5, 3.5)
        fill_w = track.width() * max(0.0, min(1.0, self.table.charge))
        if fill_w > 0.5:
            fill = QLinearGradient(track.topLeft(), track.topRight())
            fill.setColorAt(0.0, QColor("#55d9a6"))
            fill.setColorAt(1.0, QColor("#9af6ce"))
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(track.x(), track.y(), fill_w, track.height()), 3.5, 3.5)
        painter.restore()

    # -- toolbar / result painting ----------------------------------------
    def _draw_toolbar(self, painter: QPainter) -> None:
        rect = self.toolbar_rect
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 62))
        painter.drawRoundedRect(rect.translated(0, 3), 24, 24)
        painter.setPen(QPen(QColor(120, 225, 188, 82), 1.2))
        painter.setBrush(QColor(7, 19, 20, 232))
        painter.drawRoundedRect(rect, 24, 24)

        if not self._brand_rect.isNull():
            fm_brand = QFontMetrics(self.brand_font)
            text_w = fm_brand.horizontalAdvance("桌面图标台球")
            painter.setFont(self.brand_font)
            painter.setPen(QColor(245, 252, 249))
            painter.drawText(
                QRectF(self._brand_rect.x(), rect.y(), text_w + 2, rect.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                "桌面图标台球",
            )
            badge = self._badge_rect
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(124, 236, 194, 42))
            painter.drawRoundedRect(badge, 9, 9)
            painter.setFont(self.badge_font)
            painter.setPen(QColor(143, 243, 206, 245))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, "DDE")

        if self._separator_x is not None:
            painter.setPen(QPen(QColor(255, 255, 255, 32), 1.0))
            painter.drawLine(
                QPointF(self._separator_x, rect.y() + 14),
                QPointF(self._separator_x, rect.bottom() - 14),
            )

        fm_label = QFontMetrics(self.stat_label_font)
        stats = {
            "time": ("用时", format_duration(self.table.play_ms)),
            "pocketed": ("入袋", f"{self.table.pocketed_icons}/{self.table.icon_count}"),
            "shots": ("击球", str(self.table.shots)),
        }
        for key, (label, value) in stats.items():
            stat_rect = self._stat_rects.get(key)
            if stat_rect is None:
                continue
            y = stat_rect.y()
            h = stat_rect.height()
            x = stat_rect.x() + 2
            painter.setFont(self.stat_label_font)
            painter.setPen(QColor(143, 176, 167, 235))
            painter.drawText(
                QRectF(x, y, stat_rect.width(), h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )
            label_w = fm_label.horizontalAdvance(label)
            painter.setFont(self.stat_value_font)
            painter.setPen(QColor(239, 251, 246, 250))
            painter.drawText(
                QRectF(x + label_w + 5, y, stat_rect.width() - label_w - 5, h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                value,
            )

        labels = {
            "guide": "辅助线 开" if self.guide_enabled else "辅助线 关",
            "restart": "重新开始",
            "quit": "退出",
        }
        for slot in self.toolbar_buttons:
            key = slot.key
            rect_b = slot.rect
            hovered = self.hover_button == key
            pressed = self.pressed_button == key
            accent = key == "guide" and self.guide_enabled
            if accent:
                fill = QColor(112, 230, 186, 44)
            else:
                fill = QColor(255, 255, 255, 20)
            if hovered:
                fill = QColor(fill.red(), fill.green(), fill.blue(), min(255, fill.alpha() + 30))
            if pressed:
                fill = QColor(fill.red(), fill.green(), fill.blue(), min(255, fill.alpha() + 18))
            painter.setPen(
                QPen(
                    QColor(134, 233, 196, 92) if hovered or accent else QColor(255, 255, 255, 26),
                    1.0,
                )
            )
            painter.setBrush(fill)
            painter.drawRoundedRect(rect_b, 16, 16)
            painter.setFont(self.button_bold_font if accent else self.button_font)
            painter.setPen(QColor(139, 243, 204, 248) if accent else QColor(232, 246, 240, 245))
            text = labels.get(key, key)
            painter.drawText(rect_b, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def _draw_result(self, painter: QPainter) -> None:
        panel = self.result_panel_rect
        if panel.isNull():
            return
        painter.save()
        painter.fillRect(QRectF(0, 0, self.work_w, self.work_h), QColor(2, 10, 11, 128))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 108))
        painter.drawRoundedRect(panel.translated(0, 10), 28, 28)
        back = QLinearGradient(panel.topLeft(), panel.bottomRight())
        back.setColorAt(0.0, QColor(11, 34, 34, 248))
        back.setColorAt(0.58, QColor(6, 23, 23, 248))
        back.setColorAt(1.0, QColor(4, 15, 16, 248))
        painter.setPen(QPen(QColor(125, 231, 192, 112), 1.4))
        painter.setBrush(back)
        painter.drawRoundedRect(panel, 28, 28)

        cx = panel.center().x()
        top = panel.y()
        painter.setPen(QColor(244, 255, 250, 252))
        painter.setFont(self.result_title_font)
        painter.drawText(QRectF(panel.x(), top + 30, panel.width(), 56), Qt.AlignmentFlag.AlignCenter, "清台！")
        painter.setFont(self.result_sub_font)
        painter.setPen(QColor(167, 202, 192, 232))
        painter.drawText(
            QRectF(panel.x(), top + 84, panel.width(), 22),
            Qt.AlignmentFlag.AlignCenter,
            f"全部 {self.table.icon_count} 颗桌面图标已入袋",
        )
        painter.setFont(self.result_sub_font)
        painter.drawText(
            QRectF(panel.x(), top + 111, panel.width(), 20),
            Qt.AlignmentFlag.AlignCenter,
            "本局用时",
        )
        painter.setFont(self.result_big_font)
        painter.setPen(QColor(138, 242, 198, 255))
        painter.drawText(
            QRectF(panel.x(), top + 130, panel.width(), 58),
            Qt.AlignmentFlag.AlignCenter,
            format_duration(self.table.play_ms),
        )

        avg = self.table.play_ms / 1000.0 / max(1, self.table.icon_count)
        stats = (
            ("平均每颗", f"{avg:.2f} 秒"),
            ("击球次数", str(self.table.shots)),
            ("图标总数", str(self.table.icon_count)),
        )
        inner_x = panel.x() + 30.0
        inner_w = panel.width() - 60.0
        gap = 12.0
        box_w = (inner_w - 2 * gap) / 3.0
        box_y = top + 214.0
        box_h = 76.0
        for index, (label, value) in enumerate(stats):
            box = QRectF(inner_x + index * (box_w + gap), box_y, box_w, box_h)
            painter.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
            painter.setBrush(QColor(255, 255, 255, 14))
            painter.drawRoundedRect(box, 16, 16)
            painter.setFont(self.result_stat_label_font)
            painter.setPen(QColor(157, 187, 178, 235))
            painter.drawText(
                QRectF(box.x(), box.y() + 12, box.width(), 18),
                Qt.AlignmentFlag.AlignCenter,
                label,
            )
            painter.setFont(self.result_stat_value_font)
            painter.setPen(QColor(243, 252, 248, 250))
            painter.drawText(
                QRectF(box.x(), box.y() + 34, box.width(), 26),
                Qt.AlignmentFlag.AlignCenter,
                value,
            )

        for slot in self.result_buttons:
            key = slot.key
            rect = slot.rect
            hovered = self.hover_button == key
            pressed = self.pressed_button == key
            if key == "again":
                grad = QLinearGradient(rect.topLeft(), rect.topRight())
                grad.setColorAt(0.0, QColor("#94f3cb") if not pressed else QColor("#74d8ae"))
                grad.setColorAt(1.0, QColor("#67d7a7") if not pressed else QColor("#4fb98d"))
                if hovered:
                    grad.setColorAt(0.0, QColor("#a8ffdb"))
                    grad.setColorAt(1.0, QColor("#7ce8ba"))
                painter.setPen(QPen(QColor(190, 255, 230, 90), 1.0))
                painter.setBrush(grad)
                text_color = QColor("#06241b")
                font = self.button_bold_font
                text = "再来一局"
            else:
                fill = QColor(255, 255, 255, 24 if hovered else 16)
                if pressed:
                    fill = QColor(255, 255, 255, 10)
                painter.setPen(QPen(QColor(255, 255, 255, 48), 1.0))
                painter.setBrush(fill)
                text_color = QColor(235, 249, 243, 245)
                font = self.button_font
                text = "退出游戏"
            painter.drawRoundedRect(rect, 23, 23)
            painter.setFont(font)
            painter.setPen(text_color)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        painter.setFont(self.result_sub_font)
        painter.setPen(QColor(139, 166, 158, 190))
        painter.drawText(
            QRectF(panel.x(), panel.bottom() - 28, panel.width(), 18),
            Qt.AlignmentFlag.AlignCenter,
            "桌面图标未被移动或修改",
        )
        painter.restore()


def parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(
        prog="desktop-icon-billiards-dde",
        description="把 DDE 桌面软件图标变成台球的小游戏（DDE / Linux 原生版）",
    )
    parser.add_argument("--config", type=Path, default=None, help="指定 dde-desktop.conf 路径")
    parser.add_argument("--desktop-dir", type=Path, default=None, help="指定桌面目录回退路径")
    parser.add_argument("--verbose", action="store_true", help="在终端输出诊断日志")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--auto-exit", type=float, default=0.0, help=argparse.SUPPRESS)
    parser.add_argument("--screenshot", type=Path, default=None, help=argparse.SUPPRESS)
    return parser.parse_known_args(argv)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args, qt_args = parse_args(argv)
    if args.verbose or os.environ.get("DIB_DDE_VERBOSE"):
        os.environ.setdefault("DIB_DDE_VERBOSE", "1")

    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("DesktopIconBilliardsDDE")
    app.setOrganizationName("Zeno-sole")
    app.setDesktopFileName("desktop-icon-billiards-dde")

    lock_path = Path(QDir.tempPath()) / f"desktop-icon-billiards-dde-{os.getuid()}.lock"
    instance_lock = QLockFile(str(lock_path))
    instance_lock.setStaleLockTime(15000)
    if not instance_lock.tryLock(100):
        QMessageBox.information(None, APP_NAME, "游戏已经在运行中。\n请先退出已打开的桌面图标台球。")
        return 1

    # Allow Ctrl+C from a terminal to close the overlay cleanly.
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    heartbeat = QTimer()
    heartbeat.start(250)
    heartbeat.timeout.connect(lambda: None)

    try:
        screen = QApplication.primaryScreen()
        if screen is None:
            raise RuntimeError("没有可用的显示器")
        window = DdeBilliardsWindow(
            screen,
            config_path=args.config,
            desktop_dir=args.desktop_dir,
            auto_exit=args.auto_exit,
            screenshot_path=args.screenshot,
        )
        window.show()
        return int(app.exec())
    except (DesktopLayoutError, RuntimeError, OSError, ValueError) as error:
        diag.log("startup error: " + repr(error))
        traceback.print_exc()
        QMessageBox.critical(
            None,
            APP_NAME,
            f"启动失败：{error}\n\n诊断日志：{diag.log_path()}",
        )
        return 1
    except Exception as error:  # noqa: BLE001 - show unexpected startup errors to the player
        diag.log("unexpected startup error:\n" + traceback.format_exc())
        traceback.print_exc()
        QMessageBox.critical(
            None,
            APP_NAME,
            f"启动失败：{error}\n\n诊断日志：{diag.log_path()}",
        )
        return 1
    finally:
        heartbeat.stop()
        instance_lock.unlock()


__all__ = ["DdeBilliardsWindow", "main", "parse_args"]
