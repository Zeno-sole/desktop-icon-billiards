"""Pointer charging logic shared by the widget and headless tests."""
from __future__ import annotations

CHARGE_HALF_PERIOD = 1.5  # seconds to go 0 -> 100% (and 100% -> 0)


def charge_state(elapsed: float) -> tuple[float, bool]:
    """Return ``(power, falling)`` for the oscillating 1.5s charge cycle."""
    elapsed = max(0.0, float(elapsed))
    phase = (elapsed / CHARGE_HALF_PERIOD) % 2.0
    falling = phase >= 1.0
    power = 1.0 - abs(phase - 1.0)
    return max(0.0, min(1.0, power)), falling


class TablePointer:
    """Turn a held primary button into aim, oscillating charge and a shot."""

    def __init__(self):
        self.held_since: float | None = None
        self.charge_origin: tuple[float, float] | None = None
        self.charge_falling = False

    def begin(self, table, now: float, x: float, y: float) -> bool:
        if table.state != "ready" or self.held_since is not None:
            return False
        self.held_since = now
        self.charge_origin = (x, y)
        self.charge_falling = False
        table.charge = 0.0
        table.aim_at(x, y)
        return True

    def update(self, table, now: float) -> float:
        if self.held_since is None:
            return 0.0
        power, falling = charge_state(now - self.held_since)
        self.charge_falling = falling
        table.charge = power
        return power

    def finish(self, table, now: float, *, shoot: bool = True) -> float:
        """Release the charge; shoot only if the release stayed on the table."""
        if self.held_since is None:
            return 0.0
        power, falling = charge_state(now - self.held_since)
        self.charge_falling = falling
        self.held_since = None
        self.charge_origin = None
        if shoot and table.state == "ready":
            table.shoot(power, now)
        else:
            table.charge = 0.0
        return power

    def cancel(self, table) -> None:
        self.held_since = None
        self.charge_origin = None
        self.charge_falling = False
        table.charge = 0.0


__all__ = ["CHARGE_HALF_PERIOD", "TablePointer", "charge_state"]
