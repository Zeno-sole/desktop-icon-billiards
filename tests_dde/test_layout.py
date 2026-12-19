"""Headless tests for the DDE desktop layout reader and ball selection."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from dde_billiards.layout import (
    DesktopItem,
    GridMetrics,
    choose_balls,
    choose_screen_section,
    compute_grid_metrics,
    format_duration,
    load_desktop_items,
    read_desktop_file,
    read_screen_config,
)
from dde_billiards.layout import _read_ini


class GridMetricsTests(unittest.TestCase):
    def test_matches_dde_25_on_4k_200_percent_desktop(self):
        # The actual DDE 25 session: 3840x2160 physical, 200% scale, 47px dock.
        metrics = compute_grid_metrics(1920, 1033, icon_size=48, text_line_height=21)
        self.assertEqual(metrics.item_width, 81)
        self.assertEqual(metrics.item_height, 100)
        self.assertEqual(metrics.column_count, 21)
        self.assertEqual(metrics.row_count, 9)
        self.assertEqual(metrics.grid_width, 91)
        self.assertEqual(metrics.grid_height, 114)
        self.assertEqual(metrics.grid_margin_h, 5)
        self.assertEqual(metrics.grid_margin_v, 7)
        self.assertEqual(metrics.view_margin_h, 4)
        self.assertEqual(metrics.view_margin_v, 3)
        # Observed icon centres in the captured 3840x2160 DDE window: (100, 68)
        # and (282, 296) physical = (50, 34) and (141, 148) logical.
        self.assertEqual(metrics.icon_center(0, 0), (49.5, 34.0))
        self.assertEqual(metrics.icon_center(1, 0), (140.5, 34.0))
        self.assertEqual(metrics.icon_center(0, 1), (49.5, 148.0))

    def test_small_view_has_at_least_one_cell(self):
        metrics = compute_grid_metrics(200, 160, icon_size=32, text_line_height=17)
        self.assertEqual(metrics.column_count, 2)
        self.assertEqual(metrics.row_count, 1)
        self.assertGreater(metrics.grid_width, 0)
        self.assertGreater(metrics.grid_height, 0)

    def test_invalid_size_rejected(self):
        with self.assertRaises(ValueError):
            compute_grid_metrics(0, 1000)


class ConfigTests(unittest.TestCase):
    def _write(self, folder: Path, text: str) -> Path:
        path = folder / "dde-desktop.conf"
        path.write_text(text, encoding="utf-8")
        return path

    def test_parses_single_screen_grid_and_desktop_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            desktop = root / "Desktop"
            desktop.mkdir()
            app = desktop / "browser.desktop"
            app.write_text(
                "[Desktop Entry]\nName=Browser\nName[zh_CN]=浏览器\nIcon=org.deepin.browser\n",
                encoding="utf-8",
            )
            folder = desktop / "Docs"
            folder.mkdir()
            missing = desktop / "gone.desktop"
            cfg = self._write(
                root,
                "[GeneralConfig]\nAutoSort=true\n\n[SingleScreen]\n"
                f"1_0=file://{folder}\n"
                f"0_1=file://{missing}\n"
                f"0_0=file://{app}\n",
            )
            items, source = load_desktop_items(cfg, desktop_dir=desktop)
        self.assertIn("[SingleScreen]", source)
        self.assertEqual([item.filename for item in items], ["browser.desktop", "Docs"])
        self.assertEqual([(item.grid_x, item.grid_y) for item in items], [(0, 0), (1, 0)])
        first, second = items
        self.assertEqual(first.display_name, "浏览器")
        self.assertEqual(first.icon_name, "org.deepin.browser")
        self.assertTrue(first.is_desktop_file)
        self.assertTrue(second.is_dir)

    def test_chooses_first_screen_group_for_multi_monitor_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = self._write(
                root,
                "[Profile]\n1=Screen_2\n2=Screen_1\n\n"
                "[Screen_1]\n0_0=file:///tmp/a.desktop\n\n"
                "[Screen_2]\n0_0=file:///tmp/b.desktop\n",
            )
            parser = _read_ini(cfg)
            self.assertEqual(choose_screen_section(parser, screen_count=2, screen_index=1), "Screen_1")
            self.assertEqual(choose_screen_section(parser, screen_count=2, screen_index=2), "Screen_2")
            entries, group = read_screen_config(cfg, screen_count=2, screen_index=1)
            self.assertEqual(group, "Screen_1")
            self.assertEqual(entries[0].url, "file:///tmp/a.desktop")

    def test_falls_back_to_desktop_directory_when_config_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            desktop = Path(tmp) / "Desktop"
            desktop.mkdir()
            (desktop / "b.desktop").write_text("[Desktop Entry]\nName=Bee\nIcon=bee\n", encoding="utf-8")
            (desktop / "a.txt").write_text("hello", encoding="utf-8")
            (desktop / ".hidden").write_text("skip", encoding="utf-8")
            metrics = compute_grid_metrics(1920, 1080, icon_size=48, text_line_height=21)
            items, source = load_desktop_items(
                Path(tmp) / "missing.conf",
                desktop_dir=desktop,
                metrics=metrics,
            )
        self.assertIn("回退", source)
        self.assertEqual([item.filename for item in items], ["a.txt", "b.desktop"])
        self.assertEqual([(item.grid_x, item.grid_y) for item in items], [(0, 0), (0, 1)])

    def test_desktop_file_hidden_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "hidden.desktop"
            file.write_text("[Desktop Entry]\nName=H\nIcon=h\nHidden=true\n", encoding="utf-8")
            name, icon, hidden = read_desktop_file(file)
        self.assertEqual((name, icon, hidden), ("H", "h", True))


class BallSelectionTests(unittest.TestCase):
    def _item(self, index: int, kind: str) -> DesktopItem:
        path = Path(f"/tmp/item-{index}.{kind}")
        if kind == "app":
            return DesktopItem(path, path.as_uri(), 0, index, f"App {index}", "app", False, True)
        return DesktopItem(path, path.as_uri(), 0, index, f"Item {index}", "", kind == "dir", False)

    def test_sparse_desktop_is_padded_by_cloning_icons(self):
        items = [self._item(0, "app"), self._item(1, "app"), self._item(2, "file")]
        balls, real, padded, summary = choose_balls(items)
        self.assertEqual(real, 3)
        self.assertEqual(padded, 12)
        self.assertEqual(len(balls), 15)
        self.assertEqual([ball.filename for ball in balls[:3]], [item.filename for item in items])
        self.assertEqual(balls[3].filename, items[0].filename)
        self.assertIn("复制补足 15 颗", summary)

    def test_crowded_desktop_keeps_apps_and_files_before_folders(self):
        items = [self._item(index, "dir") for index in range(10)]
        items += [self._item(index, "file") for index in range(40)]
        items += [self._item(50 + index, "app") for index in range(10)]
        balls, real, padded, summary = choose_balls(items)
        self.assertEqual(real, 45)
        self.assertEqual(padded, 0)
        self.assertEqual(len(balls), 45)
        chosen_names = {ball.filename for ball in balls}
        self.assertTrue(all(f"item-{50 + i}.app" in chosen_names for i in range(10)))
        self.assertTrue(all(f"item-{i}.dir" not in chosen_names for i in range(10)))
        self.assertIn("取其中 45 颗", summary)

    def test_fifteen_items_untouched(self):
        items = [self._item(index, "app") for index in range(15)]
        balls, real, padded, summary = choose_balls(items)
        self.assertEqual((len(balls), real, padded), (15, 15, 0))
        self.assertEqual(summary, "桌面 15 个图标，共 15 颗")

    def test_duration_format(self):
        self.assertEqual(format_duration(0), "00:00")
        self.assertEqual(format_duration(61234), "01:01")
        self.assertEqual(format_duration(3_661_000), "1:01:01")


if __name__ == "__main__":
    unittest.main()
