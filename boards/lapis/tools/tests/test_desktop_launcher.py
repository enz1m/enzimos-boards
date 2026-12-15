# SPDX-License-Identifier: MIT
"""Check board launcher configuration across runtime replacements."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "installer/root/usr/lib/enzimos-lapis/desktop-launcher-policy.py"
LAUNCHER = "usr/share/enzimos-desktop/scripts/start-shell-platform"
PRISTINE = "    clean = {key: os.environ[key] for key in SESSION_ENVIRONMENT if key in os.environ}\n"
LEGACY = '    clean.update(AQ_NO_MODIFIERS="1", AQ_NO_ATOMIC="1")\n'


class DesktopLauncher(unittest.TestCase):
    def test_sets_board_policy_after_install_and_upgrade(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            launcher = root / LAUNCHER
            launcher.parent.mkdir(parents=True)
            for source in (PRISTINE, PRISTINE + LEGACY):
                launcher.write_text(source)
                launcher.chmod(0o755)
                subprocess.run([sys.executable, POLICY, root], check=True)
                updated = launcher.read_text()
                for key in ("AQ_NO_MODIFIERS", "AQ_NO_ATOMIC", "ENZUI_SLEEP_KEEP_INTERNAL_SCANOUT"):
                    self.assertEqual(updated.count(f'{key}="1"'), 1)
                self.assertEqual(launcher.stat().st_mode & 0o777, 0o755)
                subprocess.run([sys.executable, POLICY, root], check=True)
                self.assertEqual(launcher.read_text(), updated)


if __name__ == "__main__":
    unittest.main()
