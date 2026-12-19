"""Qt painting helpers for the DDE edition's table, balls and backdrop."""
from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

from .physics import BilliardsMotion

BALL_COLORS = (
    "#e5b62f",
    "#2e73cd",
    "#c84a45",
    "#8153b1",
    "#dc7a2a",
    "#2f9960",
    "#935135",
    "#3d4954",
    "#d9dde0",
)


def _shade(color: QColor, factor: float) -> QColor:
    """Lighten (factor > 1) or darken (factor < 1) while keeping alpha."""
    if factor >= 1.0:
        return QColor(
            min(255, round(color.red() + (255 - color.red()) * (factor - 1.0))),
            min(255, round(color.green() + (255 - color.green()) * (factor - 1.0))),
            min(255, round(color.blue() + (255 - color.blue()) * (factor - 1.0))),
            color.alpha(),
        )
    return QColor(
        max(0, round(color.red() * factor)),
        max(0, round(color.green() * factor)),
        max(0, round(color.blue() * factor)),
        color.alpha(),
    )


def _cover_source_rect(source_size, target_size) -> QRectF:
    sw, sh = source_size
    tw, th = target_size
    if sw <= 0 or sh <= 0 or tw <= 0 or th <= 0:
        return QRectF(0, 0, sw, sh)
    scale = max(tw / sw, th / sh)
    crop_w = tw / scale
    crop_h = th / scale
    return QRectF((sw - crop_w) / 2.0, (sh - crop_h) / 2.0, crop_w, crop_h)


def build_scene(
    width: int,
    height: int,
    dpr: float,
    wallpaper: QPixmap | None,
    table: BilliardsMotion,
) -> QPixmap:
    """Render the opaque desktop-sized backdrop, wallpaper, rail and felt."""
    phys_w = max(1, round(width * dpr))
    phys_h = max(1, round(height * dpr))
    pixmap = QPixmap(phys_w, phys_h)
    pixmap.fill(QColor(3, 10, 11, 255))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.scale(dpr, dpr)

    # Wallpaper fills the work area with the same aspect-fill behaviour DDE uses.
    if wallpaper is not None and not wallpaper.isNull():
        src = _cover_source_rect((wallpaper.width(), wallpaper.height()), (width, height))
        painter.drawPixmap(QRectF(0, 0, width, height), wallpaper, src)
    else:
        fallback = QLinearGradient(0, 0, width, height)
        fallback.setColorAt(0.0, QColor("#0d2e31"))
        fallback.setColorAt(0.55, QColor("#10272a"))
        fallback.setColorAt(1.0, QColor("#071416"))
        painter.fillRect(QRectF(0, 0, width, height), fallback)

    # Darken the wallpaper and keep the table as the focus.
    tint = QLinearGradient(0, 0, 0, height)
    tint.setColorAt(0.0, QColor(3, 13, 14, 138))
    tint.setColorAt(0.55, QColor(4, 16, 15, 112))
    tint.setColorAt(1.0, QColor(2, 8, 9, 172))
    painter.fillRect(QRectF(0, 0, width, height), tint)
    vignette = QRadialGradient(QPointF(width * 0.5, height * 0.48), max(width, height) * 0.72)
    vignette.setColorAt(0.0, QColor(0, 0, 0, 0))
    vignette.setColorAt(0.65, QColor(0, 0, 0, 25))
    vignette.setColorAt(1.0, QColor(0, 0, 0, 155))
    painter.fillRect(QRectF(0, 0, width, height), vignette)

    left, top, right, bottom = table.bounds
    play = QRectF(left, top, right - left, bottom - top)
    rail = max(12.0, min(25.0, table.height / 36.0))
    outer = play.adjusted(-rail, -rail, rail, rail)
    corner_radius = rail * 1.9

    # Soft table shadow on the wallpaper.
    for spread, alpha in ((28.0, 28), (19.0, 42), (11.0, 60)):
        shadow = play.adjusted(-rail - spread, -rail - spread + 9, rail + spread, rail + spread + 9)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, alpha))
        painter.drawRoundedRect(shadow, corner_radius + spread * 0.35, corner_radius + spread * 0.35)

    # Wooden rail.
    wood = QLinearGradient(outer.topLeft(), outer.bottomRight())
    wood.setColorAt(0.0, QColor("#9b693e"))
    wood.setColorAt(0.24, QColor("#704728"))
    wood.setColorAt(0.52, QColor("#472816"))
    wood.setColorAt(0.78, QColor("#704426"))
    wood.setColorAt(1.0, QColor("#321b0f"))
    painter.setPen(QPen(QColor(25, 13, 7, 235), 2.2))
    painter.setBrush(wood)
    painter.drawRoundedRect(outer, corner_radius, corner_radius)
    painter.setPen(QPen(QColor(255, 217, 167, 86), 1.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(outer.adjusted(2.2, 2.2, -2.2, -2.2), corner_radius - 2, corner_radius - 2)

    # Felt playing surface.
    felt_path = QPainterPath()
    felt_path.addRoundedRect(play, 4.0, 4.0)
    felt = QRadialGradient(
        QPointF(play.left() + play.width() * 0.47, play.top() + play.height() * 0.43),
        play.width() * 0.72,
    )
    felt.setColorAt(0.0, QColor("#177d5e"))
    felt.setColorAt(0.46, QColor("#0d6149"))
    felt.setColorAt(0.82, QColor("#084837"))
    felt.setColorAt(1.0, QColor("#063629"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(felt)
    painter.drawPath(felt_path)

    # Inner shadow and a fine cushion highlight.
    painter.save()
    painter.setClipPath(felt_path)
    top_shadow = QLinearGradient(0, play.top(), 0, play.top() + 46)
    top_shadow.setColorAt(0.0, QColor(0, 0, 0, 90))
    top_shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
    painter.fillRect(QRectF(play.left(), play.top(), play.width(), 46), top_shadow)
    bottom_shadow = QLinearGradient(0, play.bottom() - 38, 0, play.bottom())
    bottom_shadow.setColorAt(0.0, QColor(0, 0, 0, 0))
    bottom_shadow.setColorAt(1.0, QColor(0, 0, 0, 74))
    painter.fillRect(QRectF(play.left(), play.bottom() - 38, play.width(), 38), bottom_shadow)
    left_shadow = QLinearGradient(play.left(), 0, play.left() + 36, 0)
    left_shadow.setColorAt(0.0, QColor(0, 0, 0, 74))
    left_shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
    painter.fillRect(QRectF(play.left(), play.top(), 36, play.height()), left_shadow)
    right_shadow = QLinearGradient(play.right() - 36, 0, play.right(), 0)
    right_shadow.setColorAt(0.0, QColor(0, 0, 0, 0))
    right_shadow.setColorAt(1.0, QColor(0, 0, 0, 68))
    painter.fillRect(QRectF(play.right() - 36, play.top(), 36, play.height()), right_shadow)
    painter.restore()

    painter.setPen(QPen(QColor(166, 245, 213, 62), 1.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(play.adjusted(1.4, 1.4, -1.4, -1.4), 4.0, 4.0)

    # Rail sights (diamonds), kept clear of pocket mouths.
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(246, 236, 214, 155))
    diamond = 3.2
    for fraction in (0.125, 0.25, 0.375, 0.625, 0.75, 0.875):
        x = play.left() + play.width() * fraction
        for y in (play.top() - rail * 0.50, play.bottom() + rail * 0.50):
            path = QPainterPath()
            path.moveTo(x, y - diamond)
            path.lineTo(x + diamond, y)
            path.lineTo(x, y + diamond)
            path.lineTo(x - diamond, y)
            path.closeSubpath()
            painter.drawPath(path)
    for fraction in (0.25, 0.5, 0.75):
        y = play.top() + play.height() * fraction
        for x in (play.left() - rail * 0.50, play.right() + rail * 0.50):
            path = QPainterPath()
            path.moveTo(x, y - diamond)
            path.lineTo(x + diamond, y)
            path.lineTo(x, y + diamond)
            path.lineTo(x - diamond, y)
            path.closeSubpath()
            painter.drawPath(path)
    painter.restore()

    # Six pockets: dark leather lip and recessed hole.
    pocket = table.pocket_radius
    for px, py in table.pockets:
        painter.setPen(QPen(QColor(25, 12, 6, 235), 2.0))
        painter.setBrush(QColor(9, 6, 4, 255))
        painter.drawEllipse(QPointF(px, py), pocket + 3.6, pocket + 3.6)
        hole = QRadialGradient(QPointF(px, py - pocket * 0.15), pocket * 1.05)
        hole.setColorAt(0.0, QColor("#000000"))
        hole.setColorAt(0.72, QColor("#060302"))
        hole.setColorAt(1.0, QColor("#18100b"))
        painter.setPen(QPen(QColor(178, 129, 76, 160), 1.2))
        painter.setBrush(hole)
        painter.drawEllipse(QPointF(px, py), pocket, pocket)
        painter.setPen(QPen(QColor(255, 225, 183, 34), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(px, py), pocket * 0.72, pocket * 0.72)

    # Tiny footer credit keeping the source of the game visible in recordings.
    footer_font = QFont()
    footer_font.setPointSizeF(9.5)
    painter.setFont(footer_font)
    painter.setPen(QColor(232, 245, 240, 112))
    footer_y = min(height - 11.0, play.bottom() + rail + 26.0)
    painter.drawText(
        QRectF(0, footer_y - 16, width, 20),
        Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
        "Desktop Icon Billiards · DDE 桌面版",
    )
    painter.end()
    return pixmap


def _ball_canvas(radius: float, dpr: float) -> tuple[QPixmap, QPainter, float, float]:
    # Two physical pixels of slack keep antialiased edges crisp.
    phys = max(4, math.ceil(2 * radius * dpr) + 4)
    pixmap = QPixmap(phys, phys)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.scale(dpr, dpr)
    center = (phys / dpr) / 2.0
    return pixmap, painter, center, radius


def _gloss(painter: QPainter, cx: float, cy: float, radius: float) -> None:
    painter.save()
    clip = QPainterPath()
    clip.addEllipse(QPointF(cx, cy), radius, radius)
    painter.setClipPath(clip)
    gloss = QRadialGradient(
        QPointF(cx - radius * 0.34, cy - radius * 0.42),
        radius * 0.92,
    )
    gloss.setColorAt(0.0, QColor(255, 255, 255, 155))
    gloss.setColorAt(0.38, QColor(255, 255, 255, 40))
    gloss.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gloss)
    painter.drawEllipse(QPointF(cx, cy), radius, radius)
    painter.setBrush(QColor(255, 255, 255, 165))
    painter.drawEllipse(QPointF(cx - radius * 0.35, cy - radius * 0.43), radius * 0.22, radius * 0.12)
    painter.restore()


def build_ball_sprite(
    icon: QPixmap,
    radius: float,
    dpr: float,
    color_hex: str = "#e5b62f",
) -> QPixmap:
    """Build a glossy billiard ball with the desktop icon printed on it."""
    pixmap, painter, center, r = _ball_canvas(radius, dpr)
    color = QColor(color_hex)

    shell = QRadialGradient(
        QPointF(center - r * 0.34, center - r * 0.40),
        r * 1.55,
    )
    shell.setColorAt(0.0, _shade(color, 1.55))
    shell.setColorAt(0.34, color)
    shell.setColorAt(0.78, _shade(color, 0.72))
    shell.setColorAt(1.0, _shade(color, 0.45))
    painter.setPen(QPen(QColor(8, 13, 13, 225), 1.25))
    painter.setBrush(shell)
    painter.drawEllipse(QPointF(center, center), r, r)

    inner_r = r * 0.80
    disc = QRadialGradient(
        QPointF(center - inner_r * 0.22, center - inner_r * 0.26),
        inner_r * 1.55,
    )
    disc.setColorAt(0.0, QColor("#fffdf6"))
    disc.setColorAt(0.72, QColor("#f3eddc"))
    disc.setColorAt(1.0, QColor("#d8cfb8"))
    painter.setPen(QPen(QColor(20, 18, 15, 115), 1.1))
    painter.setBrush(disc)
    painter.drawEllipse(QPointF(center, center), inner_r, inner_r)

    # Clip the icon to the round medallion; the chosen size keeps a square
    # icon's corners just inside the circle.
    painter.save()
    clip = QPainterPath()
    clip.addEllipse(QPointF(center, center), inner_r - 0.2, inner_r - 0.2)
    painter.setClipPath(clip)
    if not icon.isNull():
        side = inner_r * 1.40
        target = QRectF(center - side / 2.0, center - side / 2.0, side, side)
        painter.drawPixmap(target, icon, QRectF(icon.rect()))
    painter.restore()

    _gloss(painter, center, center, r)
    painter.end()
    return pixmap


def build_white_sprite(radius: float, dpr: float) -> QPixmap:
    """Build the glossy white cue ball."""
    pixmap, painter, center, r = _ball_canvas(radius, dpr)
    shell = QRadialGradient(
        QPointF(center - r * 0.32, center - r * 0.39),
        r * 1.55,
    )
    shell.setColorAt(0.0, QColor("#ffffff"))
    shell.setColorAt(0.42, QColor("#f8fbfc"))
    shell.setColorAt(0.82, QColor("#d9e2e7"))
    shell.setColorAt(1.0, QColor("#a9b8c0"))
    painter.setPen(QPen(QColor(62, 78, 86, 220), 1.3))
    painter.setBrush(shell)
    painter.drawEllipse(QPointF(center, center), r, r)
    # A faint warm bounce light from the felt on the lower-right edge.
    bounce = QRadialGradient(
        QPointF(center + r * 0.36, center + r * 0.42),
        r * 0.62,
    )
    bounce.setColorAt(0.0, QColor(145, 220, 188, 42))
    bounce.setColorAt(1.0, QColor(145, 220, 188, 0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(bounce)
    painter.drawEllipse(QPointF(center, center), r, r)
    _gloss(painter, center, center, r)
    painter.end()
    return pixmap


__all__ = ["BALL_COLORS", "build_ball_sprite", "build_scene", "build_white_sprite"]
