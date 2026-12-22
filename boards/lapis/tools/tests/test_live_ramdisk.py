# SPDX-License-Identifier: MIT
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class BootModules(unittest.TestCase):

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
