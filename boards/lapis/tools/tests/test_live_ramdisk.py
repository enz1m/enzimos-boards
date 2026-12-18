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

    def test_missing_payload_blocks_switch_root(self):
        import subprocess
        import tempfile

        installer = Path(__file__).resolve().parents[2] / "installer"
        with tempfile.TemporaryDirectory() as directory:
            script = (installer / "stage.sh").read_text()
            script = script.replace("/run/", directory + "/").replace("/dev/disk/", directory + "/")
            (Path(directory) / "detect.sh").write_text("echo lapis")
            script = script.replace("/usr/lib/enzimos-lapis", directory)
            result = subprocess.run(["bash", "-c", script])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("partition missing", (Path(directory) / "installer-error").read_text())
            self.assertFalse((Path(directory) / "installer-ready").exists())
        gate = (installer / "require-staging.conf").read_text()
        self.assertIn("Requires=enzimos-live-root.service", gate)
        self.assertIn("AssertPathExists=/run/installer-ready", gate)
