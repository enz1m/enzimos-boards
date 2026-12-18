# SPDX-License-Identifier: MIT
"""Check that the wake rule reaches both live and installed systems."""
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_live


class WakeOverlay(unittest.TestCase):
    def test_wake_rule_is_shared_by_live_and_installed_roots(self):
        rule = "usr/lib/udev/rules.d/60-enzimos-lapis-wakeup.rules"
        prefix = "usr/lib/enzimos-lapis"
        expected = (0o100644, (build_live.ROOT / "live/board" / rule).read_bytes())
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            stock = root / "stock.img"
            stock.touch()
            (root / "installer-ui.zst").touch()
            (root / "helper").write_bytes(b"fixture")
            kit = root / "kit"
            for name in (
                "lapis/__init__.py", "lapis/gpt.py", "lapis/common.py",
                "lapis/cpio.py", "lapis/boot.py", "vendor/mkbootimg/mkbootimg.py",
                "vendor/mkbootimg/gki/generate_gki_certificate.py",
                "vendor/avb/avbtool.py", "vendor/avb/LICENSE", "build/load_android_test", "LICENSE",
                "tools/LICENSE.chromium",
            ):
                path = kit / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()

            def archive(files):
                self.assertEqual(files[f"{prefix}/board/{rule}"], expected)
                self.assertEqual(files[f"{prefix}/installer/{prefix}/target/{prefix}/unlock"],
                                 (0o100700, b"fixture"))
                self.assertEqual(files[f"{prefix}/installer/{prefix}/target/{rule}"], expected)
                return b""

            with patch.object(build_live.subprocess, "run"):
                build_live.stage_initrd(stock, root / "live.img", archive, root / "installer",
                                        kit, None, root / "helper")


if __name__ == "__main__":
    unittest.main()
