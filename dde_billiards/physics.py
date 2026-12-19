"""Billiards physics for desktop icons, in logical desktop pixels.

The rules and constants follow the original Desktop Icon Billiards (MIT,
https://github.com/liuxiaogang-com/desktop-icon-billiards) so the DDE edition
feels like the same game.  Nothing here depends on Qt or X11 and it can be
tested headlessly.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

EXIT_SECONDS = 0.62
RAIL_REBOUND = 0.88
BALL_IMPULSE = 0.96
ROLLING_DRAG = 0.45
STOP_SPEED = 0.008
STROKE_SECONDS = 0.082
WHITE_RETURN_SECONDS = 0.8


@dataclass
class Body:
    """One ball: centre, radius, containing rectangle and motion state."""

    x: float
    y: float
    radius: float
    bounds: tuple[float, float, float, float]
    vx: float = 0.0
    vy: float = 0.0
    angle: float = 0.0
    impact: float = 0.0


@dataclass(frozen=True)
class RoundSnapshot:
    """Value-only state captured after a complete update."""

    round_serial: int
    state: str
    icon_count: int
    pocketed_icons: int
    play_ms: int
    shots: int
    first_shot_at: float | None

    @property
    def round_seconds(self) -> int:
        return self.play_ms // 1000


class BilliardsMotion:
    """Positions and physics of the cue ball and the desktop-icon rack.

    The caller aims with :meth:`aim_at`, charges in its own input layer and
    strikes with :meth:`shoot`; :meth:`step` advances the whole simulation,
    including pocket exits and the ball-in-hand state after a scratch.
    """

    def __init__(self, work_area: tuple[float, float, float, float], icon_count: int):
        if icon_count < 1:
            raise ValueError("at least one desktop icon is required")
        self.work_area = tuple(float(value) for value in work_area)
        left, top, right, bottom = self.work_area
        width = right - left
        height = bottom - top
        if width < 2 or height < 2:
            raise ValueError("work area is too small")

        # Fit a 2:1 playing surface inside the work area, including portrait
        # and ultrawide displays, keeping room for rails, pockets and controls.
        table_height = max(1.0, math.floor(min(width * 0.88 / 2.0, height * 0.82)))
        table_width = table_height * 2.0
        x = round(left + (width - table_width) / 2.0)
        y = round(top + (height - table_height) / 2.0)
        self.bounds = (float(x), float(y), float(x) + table_width, float(y) + table_height)
        left, top, right, bottom = self.bounds
        self.width = right - left
        self.height = bottom - top

        mid = (left + right) / 2.0
        self.pockets = (
            (left, top),
            (mid, top),
            (right, top),
            (left, bottom),
            (mid, bottom),
            (right, bottom),
        )
        self.pocket_radius = float(min(49.0, max(18.0, self.height * 0.047)))

        columns = max(1, math.ceil((math.sqrt(8 * icon_count + 1) - 1) / 2))
        pitch = min(94.0, self.width * 0.45 / (columns + 0.5), self.height * 0.79 / columns)
        self.tile = float(min(64.0, pitch * 0.70))
        self.radius = float(pitch * 0.46)
        self.white_radius = float(min(25.0, self.radius * 0.9))
        self.rack: list[tuple[float, float]] = []
        for column in range(columns):
            depth = min(column + 1, icon_count - len(self.rack))
            for i in range(depth):
                px = left + self.width * 0.52 + column * pitch * 0.95
                py = (top + bottom) / 2.0 + (i - (depth - 1) / 2.0) * pitch * 0.95
                self.rack.append((px, py))

        self.round_serial = 0
        self.clock = 0.0
        self._substep_end = 0.0
        self.reset()

    def reset(self) -> None:
        left, top, _, bottom = self.bounds
        self.white = Body(
            left + self.width * 0.20,
            (top + bottom) / 2.0,
            self.white_radius,
            self.bounds,
        )
        self.icons = [Body(x, y, self.radius, self.bounds) for x, y in self.rack]
        self.bodies = [self.white, *self.icons]
        self.sunk: set[int] = set()
        self.white_sunk = False
        self.exits: dict[int, tuple[float, float, float, float, float]] = {}
        self.state = "ready"
        self.ready_for = 0.0
        self.round_serial += 1
        self.first_shot_at: float | None = None
        self.finished_at: float | None = None
        self.paused_at: float | None = None
        self.shots = 0
        self.charge = 0.0
        self.break_shot = True
        self.aim = self._aim()

    @property
    def icon_count(self) -> int:
        return len(self.icons)

    def snapshot(self) -> RoundSnapshot:
        return RoundSnapshot(
            self.round_serial,
            self.state,
            self.icon_count,
            self.pocketed_icons,
            self.play_ms,
            self.shots,
            self.first_shot_at,
        )

    def active_bodies(self) -> list[Body]:
        return [body for index, body in enumerate(self.bodies) if index not in self.sunk]

    @property
    def pocketed_icons(self) -> int:
        return len(self.sunk) - (0 in self.sunk)

    @property
    def play_ms(self) -> int:
        if self.first_shot_at is None:
            return 0
        end = self.finished_at if self.finished_at is not None else self.clock
        return max(0, round((end - self.first_shot_at) * 1000))

    def pause(self, now: float) -> None:
        if self.paused_at is None:
            self.paused_at = now

    def resume(self, now: float) -> None:
        if self.paused_at is None:
            return
        gap = max(0.0, now - self.paused_at)
        if self.first_shot_at is not None and self.finished_at is None:
            self.first_shot_at += gap
        self.paused_at = None

    # -- aiming ------------------------------------------------------------
    def _aim(self) -> tuple[float, float]:
        x, y = self.white.x, self.white.y
        targets = [body for index, body in enumerate(self.icons, 1) if index not in self.sunk]
        target = min(
            targets,
            key=lambda body: (body.x - x) ** 2 + (body.y - y) ** 2,
            default=None,
        )
        if target is None:
            return 1.0, 0.0
        if self.break_shot:
            return 1.0, 0.022
        shot = self._pocket_shot(targets)
        dx, dy = (shot[0] - x, shot[1] - y) if shot else (target.x - x, target.y - y)
        distance = max(1.0, math.hypot(dx, dy))
        return dx / distance, dy / distance

    @staticmethod
    def _clear(x, y, tx, ty, others, radius):
        dx, dy = tx - x, ty - y
        length = dx * dx + dy * dy
        for other in others:
            t = max(0.0, min(1.0, ((other.x - x) * dx + (other.y - y) * dy) / max(1.0, length)))
            if math.hypot(other.x - x - t * dx, other.y - y - t * dy) < other.radius + radius:
                return False
        return True

    def _pocket_shot(self, targets):
        white = self.white
        left, top, right, bottom = self.bounds
        candidates = []
        for target in targets:
            for px, py in self.pockets:
                dx, dy = px - target.x, py - target.y
                distance = math.hypot(dx, dy)
                if distance < 1:
                    continue
                ux, uy = dx / distance, dy / distance
                contact = target.radius + white.radius
                gx, gy = target.x - ux * contact, target.y - uy * contact
                if not (
                    left + white.radius <= gx <= right - white.radius
                    and top + white.radius <= gy <= bottom - white.radius
                ):
                    continue
                wx, wy = gx - white.x, gy - white.y
                approach = math.hypot(wx, wy)
                alignment = (wx * ux + wy * uy) / max(1.0, approach)
                if alignment > 0.53:
                    candidates.append(((approach + distance) / alignment, target, px, py, gx, gy))
        for _, target, px, py, gx, gy in sorted(candidates, key=lambda shot: shot[0]):
            others = [body for body in targets if body is not target]
            if self._clear(white.x, white.y, gx, gy, others, white.radius) and self._clear(
                target.x, target.y, px, py, others, target.radius
            ):
                return gx, gy
        return None

    def aim_at(self, x: float, y: float) -> None:
        if self.state != "ready":
            return
        dx, dy = x - self.white.x, y - self.white.y
        length = math.hypot(dx, dy)
        if length > 2:
            self.aim = (dx / length, dy / length)

    def shoot(self, power: float, now: float | None = None) -> bool:
        if self.state != "ready":
            return False
        self.state = "stroke"
        self.stroke = 0.0
        self.power = self._shot_speed(power)
        self.break_shot = False
        self.shots += 1
        if self.first_shot_at is None:
            self.first_shot_at = self.clock if now is None else now
            self.clock = max(self.clock, self.first_shot_at)
        return True

    def _shot_speed(self, power: float) -> float:
        return self.height * (0.12 + 3.05 * max(0.0, min(1.0, power))) * 1.58

    def cue(self):
        """Return the cue stick as ``(tip, tail)`` in desktop coordinates."""
        if self.state not in ("ready", "stroke"):
            return None
        dx, dy = self.aim
        pull = 12.0 + 34.0 * self.charge
        gap = pull * max(0.0, 1.0 - self.stroke / STROKE_SECONDS) if self.state == "stroke" else pull
        tip = (
            self.white.x - dx * (self.white.radius + gap),
            self.white.y - dy * (self.white.radius + gap),
        )
        length = min(440.0, self.height * 0.48)
        left, top, right, bottom = self.work_area
        for value, direction, low, high in (
            (tip[0], -dx, left + 5, right - 5),
            (tip[1], -dy, top + 5, bottom - 5),
        ):
            if abs(direction) > 1e-6:
                edge = high if direction > 0 else low
                length = min(length, max(0.0, (edge - value) / direction))
        return tip, (tip[0] - dx * length, tip[1] - dy * length)

    def aim_guide(self):
        return self.aim_preview()[0]

    def aim_preview(self):
        """Predict the cue ball's path and collision circles for the guide.

        Returns ``(lines, circles)``; each line is ``(role, start, end)`` and
        each circle is ``(role, centre, radius)``.  It only follows the first
        contact geometry and does not pretend to predict distance or spin.
        """
        if self.state != "ready":
            return (), ()
        x, y, radius = self.white.x, self.white.y, self.white.radius
        dx, dy = self.aim
        targets = [body for index, body in enumerate(self.icons, 1) if index not in self.sunk]
        origin = (x, y)
        hit, kind, contact, velocity = self._guide_leg(origin, (dx, dy), radius, targets)
        lines = []
        gap = radius + 5.0
        if math.dist(origin, hit) > gap:
            lines.append(("incoming", (x + dx * gap, y + dy * gap), hit))
        vx, vy = velocity
        outgoing = []
        circles = []
        if kind == "rail":
            hit_x, hit_y = contact
            rebound = (-vx * RAIL_REBOUND if hit_x else vx, -vy * RAIL_REBOUND if hit_y else vy)
            outgoing.append(("white", hit, rebound, radius, targets))
            circles.append(("ghost", hit, radius))
        elif kind == "ball":
            target = contact
            target_pos = (target.x, target.y)
            separation = math.dist(hit, target_pos)
            circles.append(("ghost", hit, radius))
            circles.append(("target", target_pos, target.radius))
            if separation > 1e-6:
                nx, ny = (target.x - hit[0]) / separation, (target.y - hit[1]) / separation
                impulse = (vx * nx + vy * ny) * BALL_IMPULSE
                pushed = (impulse * nx, impulse * ny)
                other_targets = [body for body in targets if body is not target]
                outgoing.append(("white", hit, (vx - pushed[0], vy - pushed[1]), radius, other_targets))
                outgoing.append(("target", target_pos, pushed, target.radius, other_targets))
        for role, start, motion, size, obstacles in outgoing:
            end, _, _, _ = self._guide_leg(start, motion, size, obstacles)
            if math.dist(start, end) >= 2.0:
                lines.append((role, start, end))
        return tuple(lines), tuple(circles)

    def _guide_leg(self, origin, velocity, radius, obstacles):
        x, y = origin
        speed = math.hypot(*velocity)
        if speed <= 1e-9:
            return origin, "stop", None, (0.0, 0.0)
        dx, dy = velocity[0] / speed, velocity[1] / speed
        distance, kind, contact = self._boundary_event(origin, (dx, dy), radius)
        for body in obstacles:
            entry = self._ray_circle(x, y, dx, dy, body.x, body.y, radius + body.radius)
            if entry is not None and entry < distance:
                distance, kind, contact = entry, "ball", body
        return (x + dx * distance, y + dy * distance), kind, contact, velocity

    def _boundary_event(self, origin, direction, radius):
        """First rail or pocket contact, shared by the guide and moving balls."""
        x, y = origin
        dx, dy = direction
        left, top, right, bottom = self.bounds
        rail_x = (
            ((right - radius if dx > 0 else left + radius) - x) / dx
            if abs(dx) > 1e-6
            else math.inf
        )
        rail_y = (
            ((bottom - radius if dy > 0 else top + radius) - y) / dy
            if abs(dy) > 1e-6
            else math.inf
        )
        rail = max(0.0, min(rail_x, rail_y))
        contact = (rail_x <= rail + 1e-6, rail_y <= rail + 1e-6)
        distance, kind = rail, "rail"
        edge_x = ((right if dx > 0 else left) - x) / dx if abs(dx) > 1e-6 else math.inf
        edge_y = ((bottom if dy > 0 else top) - y) / dy if abs(dy) > 1e-6 else math.inf
        edge = min(edge_x, edge_y)
        for px, py in self.pockets:
            entry = self._ray_circle(x, y, dx, dy, px, py, self.pocket_radius + radius * 0.55)
            if entry is None:
                continue
            corner_mouth = (
                px in (left, right)
                and math.isfinite(edge)
                and edge >= 0
                and (x + dx * edge - px) ** 2 + (y + dy * edge - py) ** 2
                <= self.pocket_radius**2
            )
            if entry <= distance or (kind == "rail" and corner_mouth):
                distance, kind, contact = entry, "pocket", (px, py)
        return distance, kind, contact

    @staticmethod
    def _ray_circle(x, y, dx, dy, cx, cy, radius):
        offset_x, offset_y = cx - x, cy - y
        forward = offset_x * dx + offset_y * dy
        across = offset_x * dy - offset_y * dx
        clearance = radius * radius - across * across
        if forward > 0 and clearance > 0:
            return max(0.0, forward - math.sqrt(clearance))
        return None

    # -- simulation --------------------------------------------------------
    def step(self, dt: float, now: float) -> None:
        dt = max(0.0, min(0.05, dt))
        if self.exits:
            self.exits = {
                index: (x, y, tx, ty, age + dt)
                for index, (x, y, tx, ty, age) in self.exits.items()
                if age + dt < EXIT_SECONDS
            }
        if self.state == "finished":
            return
        self.clock = now
        if self.state == "return_white":
            self.ready_for += dt
            if self.ready_for >= WHITE_RETURN_SECONDS:
                self.state = "ball_in_hand"
                self._auto_place()
            return
        if self.state == "ball_in_hand":
            return
        if self.state == "ready":
            self.ready_for += dt
            return
        if self.state == "stroke":
            self.stroke += dt
            if self.stroke < STROKE_SECONDS:
                return
            self.white.vx = self.aim[0] * self.power
            self.white.vy = self.aim[1] * self.power
            self.state = "rolling"
            dt = self.stroke - STROKE_SECONDS
            self._substep_end = now - dt

        speed = max((math.hypot(body.vx, body.vy) for body in self.active_bodies()), default=0.0)
        steps = max(1, math.ceil(dt * max(180.0, speed / max(0.5, self.white_radius) * 1.7)))
        h = dt / steps
        for substep in range(steps):
            self._substep_end = now - (steps - substep - 1) * h
            motion = {}
            for index, body in enumerate(self.bodies):
                if index in self.sunk:
                    continue
                speed = math.hypot(body.vx, body.vy)
                pocket = self._in_pocket(body)
                if pocket is None and speed:
                    distance, kind, contact = self._boundary_event(
                        (body.x, body.y), (body.vx / speed, body.vy / speed), body.radius
                    )
                    if kind == "pocket" and distance <= speed * h:
                        pocket = contact
                body.x += body.vx * h
                body.y += body.vy * h
                if pocket is not None:
                    self.sunk.add(index)
                    if index == 0:
                        self.white_sunk = True
                    else:
                        self._start_exit(index, body, pocket)
                else:
                    before_wall = (body.x, body.y, body.vx, body.vy)
                    self._walls(body)
                    if before_wall == (body.x, body.y, body.vx, body.vy):
                        motion[id(body)] = before_wall
            active = self.active_bodies()
            self._collisions(active, h, motion)
            for body in active:
                self._walls(body)
                speed = math.hypot(body.vx, body.vy)
                if speed:
                    drag = max(0.0, 1.0 - self.height * ROLLING_DRAG * h / speed)
                    body.vx *= drag
                    body.vy *= drag
                body.impact *= math.exp(-h * 12.0)
                body.angle *= math.exp(-h * 4.0)

        cleared = self.pocketed_icons == len(self.icons)
        if cleared or max(
            (math.hypot(body.vx, body.vy) for body in self.active_bodies()), default=0.0
        ) < self.height * STOP_SPEED:
            for body in self.bodies:
                body.vx = body.vy = body.impact = body.angle = 0.0
            self.charge = 0.0
            self.ready_for = 0.0
            if cleared:
                self.state = "finished"
                self.finished_at = now
            elif self.white_sunk:
                self.state = "return_white"
            else:
                self.state = "ready"
                self.aim = self._aim()

    def _in_pocket(self, body):
        capture = self.pocket_radius + body.radius * 0.55
        return next(
            (
                (x, y)
                for x, y in self.pockets
                if (body.x - x) ** 2 + (body.y - y) ** 2 < capture * capture
            ),
            None,
        )

    def _start_exit(self, index, body, pocket):
        px, py = pocket
        self.exits[index] = (body.x, body.y, px, py, 0.0)

    def exit_visual(self, index: int):
        """Return ``(x, y, fade, scale, spin)`` for a sinking icon, or None."""
        exit_state = self.exits.get(index)
        if exit_state is None:
            return None
        x, y, tx, ty, age = exit_state
        progress = min(1.0, age / EXIT_SECONDS)
        slide = min(1.0, progress / 0.5)
        travel = slide * slide * (3.0 - 2.0 * slide)
        fade = max(0.0, min(1.0, (progress - 0.40) / 0.60))
        shrink = max(0.0, min(1.0, (progress - 0.10) / 0.80))
        scale = 1.0 - 0.70 * shrink * shrink * (3.0 - 2.0 * shrink)
        left, _, right, _ = self.work_area
        spin = (260.0 if tx < (left + right) / 2.0 else -260.0) * progress**2
        return (
            x + (tx - x) * travel,
            y + (ty - y) * travel,
            fade,
            scale,
            spin,
        )

    def place_white(self, x: float, y: float) -> bool:
        if self.state != "ball_in_hand":
            return False
        left, top, right, bottom = self.bounds
        radius = self.white.radius
        if not (left + radius <= x <= right - radius and top + radius <= y <= bottom - radius):
            return False
        if any(math.hypot(x - px, y - py) < self.pocket_radius + radius for px, py in self.pockets):
            return False
        if any(
            math.hypot(x - body.x, y - body.y) < radius + body.radius + 2.0
            for body in self.active_bodies()
        ):
            return False
        self.white.x = x
        self.white.y = y
        self.sunk.discard(0)
        self.white_sunk = False
        self.state = "ready"
        self.ready_for = 0.0
        self.aim = self._aim()
        return True

    def _auto_place(self) -> bool:
        left, top, _, _ = self.bounds
        for fx in (0.20, 0.31, 0.42, 0.54, 0.66, 0.78):
            for fy in (0.5, 0.31, 0.69, 0.19, 0.81):
                if self.place_white(left + self.width * fx, top + self.height * fy):
                    return True
        return False

    def _walls(self, body: Body) -> None:
        speed = math.hypot(body.vx, body.vy)
        if speed:
            _, kind, _ = self._boundary_event(
                (body.x, body.y), (body.vx / speed, body.vy / speed), body.radius
            )
            if kind == "pocket":
                return
        left, top, right, bottom = self.bounds
        for axis, velocity, low, high in (
            ("x", "vx", left + body.radius, right - body.radius),
            ("y", "vy", top + body.radius, bottom - body.radius),
        ):
            position = getattr(body, axis)
            speed_component = getattr(body, velocity)
            if position < low or position > high:
                setattr(body, axis, max(low, min(high, position)))
                if (position < low and speed_component < 0) or (
                    position > high and speed_component > 0
                ):
                    setattr(body, velocity, -speed_component * RAIL_REBOUND)
                    body.impact = max(
                        body.impact,
                        min(0.23, abs(speed_component) / self.height * 0.25),
                    )

    def _collisions(self, bodies, dt: float = 0.0, motion=None) -> None:
        cell = max(1.0, self.radius * 2.0)
        buckets: dict[tuple[int, int], list[Body]] = defaultdict(list)
        for body in bodies:
            gx = math.floor(body.x / cell)
            gy = math.floor(body.y / cell)
            for y in range(gy - 1, gy + 2):
                for x in range(gx - 1, gx + 2):
                    for other in buckets.get((x, y), ()):
                        straight = motion is not None and all(
                            motion.get(id(ball)) == (ball.x, ball.y, ball.vx, ball.vy)
                            for ball in (other, body)
                        )
                        self._collide(other, body, dt if straight else 0.0)
            buckets[gx, gy].append(body)

    def _collide(self, a: Body, b: Body, dt: float = 0.0) -> None:
        dx = b.x - a.x
        dy = b.y - a.y
        limit = a.radius + b.radius
        contact_normal = None
        rvx, rvy = b.vx - a.vx, b.vy - a.vy
        speed = math.hypot(rvx, rvy)
        if dt > 0 and speed > 1e-6:
            sx, sy = dx - rvx * dt, dy - rvy * dt
            if sx * sx + sy * sy >= limit * limit:
                entry = self._ray_circle(0.0, 0.0, -rvx / speed, -rvy / speed, sx, sy, limit)
                if entry is not None and entry <= speed * dt:
                    hit_time = entry / speed
                    contact_normal = (
                        (sx + rvx * hit_time) / limit,
                        (sy + rvy * hit_time) / limit,
                    )
        if contact_normal is None and dx * dx + dy * dy >= limit * limit:
            return
        distance = math.hypot(dx, dy)
        nx, ny = (dx / distance, dy / distance) if distance > 1e-6 else (1.0, 0.0)
        correction = max(0.0, limit - distance) * 0.5
        a.x -= nx * correction
        a.y -= ny * correction
        b.x += nx * correction
        b.y += ny * correction
        if contact_normal is not None:
            nx, ny = contact_normal
        closing = (b.vx - a.vx) * nx + (b.vy - a.vy) * ny
        if closing >= 0:
            return
        impulse = -closing * BALL_IMPULSE
        a.vx -= nx * impulse
        a.vy -= ny * impulse
        b.vx += nx * impulse
        b.vy += ny * impulse
        impact = min(0.23, impulse / self.height * 0.30)
        a.impact = max(a.impact, impact)
        b.impact = max(b.impact, impact)
        a.angle -= ny * impact * 95.0
        b.angle += ny * impact * 95.0


__all__ = [
    "BilliardsMotion",
    "Body",
    "RoundSnapshot",
    "STROKE_SECONDS",
    "WHITE_RETURN_SECONDS",
]
