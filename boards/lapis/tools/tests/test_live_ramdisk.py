# SPDX-License-Identifier: MIT
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import live_ramdisk


class BootModules(unittest.TestCase):
    def test_selects_dependencies_and_accepts_builtins(self):
        metadata = {
            "modules.builtin": b"kernel/xhci-pci.ko\n",
            "modules.dep": (b"kernel/uas.ko.zst: kernel/usb-storage.ko.zst\n"
                            b"kernel/usb-storage.ko.zst:\nkernel/xe.ko.zst:\n"),
        }
        with patch.object(live_ramdisk, "read_live", lambda _, path: metadata[path.name]):
            paths, _ = live_ramdisk.module_files(None, Path(), ["uas", "xhci_pci"])
            self.assertEqual(paths, {"kernel/uas.ko.zst", "kernel/usb-storage.ko.zst"})
            with self.assertRaisesRegex(ValueError, "corebootdrm"):
                live_ramdisk.module_files(None, Path(), ["corebootdrm"])
