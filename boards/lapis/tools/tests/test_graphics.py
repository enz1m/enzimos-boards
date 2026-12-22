# SPDX-License-Identifier: MIT
"""Exercise the display preparation sequence without touching real DRM devices."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "graphics", ROOT / "live/board/usr/lib/enzimos-lapis/prepare-graphics.py")
graphics = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(graphics)


class Graphics(unittest.TestCase):
    def setUp(self):
        def replace(target, name, **kwargs):
            return self.enterContext(patch.object(target, name, **kwargs))

        self.env = self.enterContext(patch.dict(graphics.os.environ, ENZIMOS_LAPIS_XE_READY="1"))
        self.sleep = replace(graphics.time, "sleep")
        self.ready = replace(graphics, "framebuffer_ready", return_value=True)
        self.panel = replace(graphics, "panel_ready", return_value=False)
        self.xe = replace(graphics, "XE")
        self.xe.exists.return_value = False
        (self.xe / "refcnt").read_text.return_value = "0"
        self.modprobe = replace(graphics, "modprobe")
        self.run = replace(graphics.subprocess, "run")
        self.run.return_value.returncode = 1
        replace(graphics, "Path", side_effect=lambda path: Mock(
            glob=Mock(return_value=[Mock()] if path == "/dev/dri" else [])))

    def test_early_driver_load_blocks_preparation(self):
        self.xe.exists.return_value = True
        with self.assertRaisesRegex(RuntimeError, "loaded before"):
            graphics.main()
        self.modprobe.assert_not_called()

    def test_busy_drm_blocks_removal(self):
        self.run.return_value.returncode = 0
        with self.assertRaisesRegex(RuntimeError, "already in use"):
            graphics.main()
        self.assertNotIn(call("-r", "xe"), self.modprobe.call_args_list)

    def test_module_reference_blocks_removal(self):
        (self.xe / "refcnt").read_text.return_value = "1"
        with self.assertRaisesRegex(RuntimeError, "still referenced"):
            graphics.main()
        self.assertNotIn(call("-r", "xe"), self.modprobe.call_args_list)
