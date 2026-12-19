"""Offscreen UI smoke test for the DDE overlay (run with QT_QPA_PLATFORM=offscreen)."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DIB_DDE_LOG", "/tmp/desktop-icon-billiards-dde-test.log")

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from dde_billiards.app import DdeBilliardsWindow


class OffscreenWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_window_builds_racks_and_shoots_offscreen(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            desktop = root / "Desktop"
            desktop.mkdir()
            icon_path = root / "test-icon.png"
            icon = QPixmap(64, 64)
            icon.fill(Qt.GlobalColor.red)
            self.assertTrue(icon.save(str(icon_path)))
            app_file = desktop / "demo.desktop"
            app_file.write_text(
                "[Desktop Entry]\nName=Demo App\nName[zh_CN]=演示应用\n"
                f"Icon={icon_path}\nType=Application\n",
                encoding="utf-8",
            )
            note = desktop / "note.txt"
            note.write_text("hello", encoding="utf-8")
            config = root / "dde-desktop.conf"
            config.write_text(
                "[GeneralConfig]\nAutoSort=true\n\n[SingleScreen]\n"
                f"0_0=file://{note}\n"
                f"1_0=file://{app_file}\n",
                encoding="utf-8",
            )

            with patch("dde_billiards.app.load_wallpaper", return_value=None):
                window = DdeBilliardsWindow(
                    self.app.primaryScreen(),
                    config_path=config,
                    desktop_dir=desktop,
                )
            try:
                window.show()
                self.app.processEvents()
                window.timer.stop()
                window.intro_active = False
                window.result_visible = False

                self.assertEqual(window.size().width(), window.work_w)
                self.assertEqual(window.size().height(), window.work_h)
                self.assertEqual(len(window.items), 2)
                self.assertEqual(len(window.balls), 15)
                self.assertEqual(window.real_count, 2)
                self.assertEqual(window.padded, 13)
                self.assertEqual(len(window.ball_sprites), 15)
                self.assertFalse(window.white_sprite.isNull())
                self.assertFalse(window.scene.isNull())
                self.assertFalse(window.grab().isNull())

                # Guide toggle callback used by the toolbar hit target.
                self.assertTrue(window.guide_enabled)
                window._activate_button("guide")
                self.assertFalse(window.guide_enabled)
                window._activate_button("guide")
                self.assertTrue(window.guide_enabled)

                # Pressing inside the table charges; releasing inside shoots.
                left, top, right, bottom = window.table.bounds
                pos = QPoint(int((left + right) / 2 - 120), int((top + bottom) / 2))
                QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=pos)
                self.assertIsNotNone(window.pointer.held_since)
                window.pointer.update(window.table, window.pointer.held_since + 0.75)
                self.assertAlmostEqual(window.table.charge, 0.5, places=2)
                QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=pos)
                self.assertIsNone(window.pointer.held_since)
                self.assertEqual(window.table.shots, 1)
                self.assertIn(window.table.state, ("stroke", "rolling"))
                self.assertIsNotNone(window.table.first_shot_at)
                self.assertFalse(window.grab().isNull())

                # Finish the round and verify the result card appears and restarts.
                table = window.table
                table.first_shot_at = 10.0
                table.finished_at = 95.35
                table.clock = 96.0
                table.shots = 23
                table.sunk = set(range(0, len(table.icons) + 1))
                for body in table.bodies:
                    body.vx = body.vy = 0.0
                table.state = "finished"
                window._finish_logged = False
                window._result_logged = False
                window.result_visible = False
                window._tick()
                self.assertTrue(window.result_visible)
                self.assertEqual(len(window.result_buttons), 2)
                self.assertFalse(window.grab().isNull())

                window._activate_button("again")
                self.assertEqual(table.state, "ready")
                self.assertEqual(table.round_serial, 2)
                self.assertEqual(table.play_ms, 0)
                self.assertFalse(window.result_visible)
            finally:
                window.close()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
