"""Headless tests for physics, charging and round state transitions."""
from __future__ import annotations

import math
import unittest

from dde_billiards.control import TablePointer, charge_state
from dde_billiards.physics import BilliardsMotion, EXIT_SECONDS


class ChargeTests(unittest.TestCase):
    def test_triangle_wave_rises_and_falls_each_one_and_a_half_seconds(self):
        self.assertEqual(charge_state(0.0), (0.0, False))
        self.assertAlmostEqual(charge_state(0.75)[0], 0.5)
        self.assertFalse(charge_state(0.75)[1])
        power, falling = charge_state(1.5)
        self.assertAlmostEqual(power, 1.0)
        self.assertTrue(falling)
        power, falling = charge_state(2.25)
        self.assertAlmostEqual(power, 0.5)
        self.assertTrue(falling)
        power, falling = charge_state(3.0)
        self.assertAlmostEqual(power, 0.0)
        self.assertFalse(falling)

    def test_pointer_release_shoots_only_when_on_table(self):
        table = BilliardsMotion((0, 0, 1920, 1033), 15)
        pointer = TablePointer()
        self.assertTrue(pointer.begin(table, 10.0, 900, 500))
        pointer.update(table, 10.75)
        self.assertAlmostEqual(table.charge, 0.5)
        pointer.finish(table, 10.75, shoot=False)
        self.assertEqual(table.shots, 0)
        self.assertEqual(table.charge, 0.0)
        self.assertEqual(table.state, "ready")

        self.assertTrue(pointer.begin(table, 20.0, 900, 500))
        pointer.finish(table, 20.75, shoot=True)
        self.assertEqual(table.shots, 1)
        self.assertEqual(table.state, "stroke")
        self.assertEqual(table.first_shot_at, 20.75)

    def test_begin_is_ignored_unless_ready(self):
        table = BilliardsMotion((0, 0, 1920, 1033), 15)
        table.state = "rolling"
        pointer = TablePointer()
        self.assertFalse(pointer.begin(table, 1.0, 500, 500))
        self.assertIsNone(pointer.held_since)


class PhysicsTests(unittest.TestCase):
    def setUp(self):
        self.table = BilliardsMotion((0, 0, 1920, 1033), 15)

    def test_table_is_centered_two_to_one_inside_work_area(self):
        left, top, right, bottom = self.table.bounds
        self.assertEqual((right - left, bottom - top), (1688.0, 844.0))
        self.assertEqual((left, top), (116.0, 94.0))
        self.assertEqual(len(self.table.pockets), 6)
        self.assertEqual(len(self.table.icons), 15)
        self.assertAlmostEqual(self.table.radius, 43.24, places=2)
        self.assertAlmostEqual(self.table.white_radius, 25.0, places=2)
        self.assertEqual(self.table.state, "ready")
        self.assertEqual(self.table.round_serial, 1)

    def test_aim_preview_returns_guiding_geometry(self):
        white = self.table.white
        target = self.table.icons[-1]
        self.table.aim_at(target.x, target.y)
        lines, circles = self.table.aim_preview()
        self.assertTrue(lines)
        self.assertTrue(any(role == "incoming" for role, _, _ in lines))
        self.assertTrue(any(role == "ghost" for role, _, _ in circles))
        self.assertAlmostEqual(white.vx, 0.0)
        cue = self.table.cue()
        self.assertIsNotNone(cue)
        self.assertTrue(math.isfinite(cue[0][0]) and math.isfinite(cue[0][1]))

    def test_shot_moves_white_and_starts_timer(self):
        table = self.table
        target = table.icons[0]
        table.aim_at(target.x, target.y)
        x0, y0 = table.white.x, table.white.y
        self.assertTrue(table.shoot(1.0, now=10.0))
        self.assertEqual(table.play_ms, 0)
        table.step(0.016, 10.016)
        table.step(0.016, 10.032)
        table.step(0.016, 10.048)
        table.step(0.016, 10.064)
        table.step(0.016, 10.08)
        table.step(0.016, 10.1)
        table.step(0.016, 11.0)
        self.assertEqual(table.state, "rolling")
        self.assertGreater(math.hypot(table.white.x - x0, table.white.y - y0), 20)
        self.assertGreater(table.play_ms, 0)
        # The shot eventually comes to rest again.
        for index in range(600):
            table.step(0.016, 11.1 + index * 0.016)
            if table.state != "rolling":
                break
        self.assertIn(table.state, ("ready", "return_white", "ball_in_hand", "finished"))

    def test_ball_collision_transfers_momentum(self):
        table = self.table
        table.state = "rolling"
        table.first_shot_at = 0.0
        white = table.white
        target = table.icons[0]
        white.x, white.y, white.vx, white.vy = 400.0, 500.0, 900.0, 0.0
        target.x, target.y, target.vx, target.vy = 520.0, 500.0, 0.0, 0.0
        for other in table.icons[1:]:
            other.x, other.y = 1500.0, 150.0 + 40 * (table.icons.index(other))
            other.vx = other.vy = 0.0
        for frame in range(40):
            table.step(1 / 60, 0.016 * (frame + 1))
            if target.vx > 1.0:
                break
        self.assertGreater(target.vx, 1.0)
        self.assertLess(white.vx, 900.0)
        self.assertGreaterEqual(
            math.hypot(target.x - white.x, target.y - white.y),
            white.radius + target.radius - 0.5,
        )

    def test_last_icon_sinking_clears_and_stops_clock(self):
        table = BilliardsMotion((0, 0, 1920, 1033), 1)
        table.state = "rolling"
        table.first_shot_at = 10.0
        left, top, _, _ = table.bounds
        icon = table.icons[0]
        icon.x, icon.y = left + table.pocket_radius, top + table.pocket_radius
        icon.vx, icon.vy = 0.0, 0.0
        table.step(0.016, 12.5)
        self.assertEqual(table.pocketed_icons, 1)
        self.assertEqual(table.state, "finished")
        self.assertIsNotNone(table.finished_at)
        self.assertEqual(table.play_ms, 2500)
        table.step(0.016, 20.0)
        self.assertEqual(table.play_ms, 2500)

    def test_white_scratch_auto_returns_after_motion_stops(self):
        table = self.table
        table.state = "rolling"
        table.first_shot_at = 0.0
        left, top, _, _ = table.bounds
        table.white.x = left + 20.0
        table.white.y = top + 20.0
        table.white.vx = table.white.vy = 10.0
        for index, icon in enumerate(table.icons):
            icon.x, icon.y = 1400.0, 200.0 + index * 25.0
            icon.vx = icon.vy = 0.0
        table.step(0.016, 0.016)
        self.assertTrue(table.white_sunk)
        self.assertIn(table.state, ("return_white", "ball_in_hand", "ready"))
        for step in range(80):
            table.step(0.02, 0.02 * (step + 2))
            if table.state == "ready":
                break
        self.assertEqual(table.state, "ready")
        self.assertFalse(table.white_sunk)
        self.assertNotIn(0, table.sunk)
        self.assertGreater(table.white.x, left + 100)

    def test_place_white_rejects_overlapping_and_pocket_positions(self):
        table = self.table
        table.state = "ball_in_hand"
        left, top, right, bottom = table.bounds
        self.assertFalse(table.place_white(left, top))
        icon = table.icons[0]
        self.assertFalse(table.place_white(icon.x, icon.y))
        self.assertTrue(table.place_white(left + 250.0, top + 200.0))
        self.assertEqual(table.state, "ready")
        self.assertEqual((table.white.x, table.white.y), (left + 250.0, top + 200.0))

    def test_exit_animation_finishes_within_expected_time(self):
        table = BilliardsMotion((0, 0, 1920, 1033), 1)
        icon = table.icons[0]
        table._start_exit(1, icon, table.pockets[0])
        first = table.exit_visual(1)
        self.assertIsNotNone(first)
        self.assertEqual(first[2], 0.0)  # fade
        self.assertEqual(first[3], 1.0)  # scale
        self.assertIsNone(table.exit_visual(2))
        table.state = "finished"
        table.finished_at = 0.0
        for index in range(30):
            table.step(0.05, 1.0 + index * 0.05)
        self.assertNotIn(1, table.exits)
        self.assertIsNone(table.exit_visual(1))


if __name__ == "__main__":
    unittest.main()
