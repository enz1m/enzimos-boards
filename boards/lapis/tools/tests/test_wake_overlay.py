# SPDX-License-Identifier: MIT
"""Check that the wake rule reaches both live and installed systems."""
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_live
from lapis.cpio import archive, members
from lapis.common import sha256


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

            with patch.object(build_live.subprocess, "run"):
                files, packed = build_live.stage_initrd(stock, root / "live.img", archive,
                                                        root / "installer", kit, None)
            self.assertEqual(files[f"{prefix}/board/{rule}"], expected)
            self.assertEqual(files[f"{prefix}/installer/{prefix}/target/{rule}"], expected)
            graphics = "etc/systemd/system/enzimos-lapis-graphics.service.d/10-installed.conf"
            self.assertNotIn(graphics, files)
            self.assertIn(b"ENZIMOS_LAPIS_XE_READY=1",
                          files[f"{prefix}/installer/{prefix}/target/{graphics}"][1])
            audio = "etc/systemd/system/enzimos-lapis-audio.service"
            self.assertNotIn(audio, files)
            target = f"{prefix}/installer/{prefix}/target"
            self.assertIn(b"After=enzimos-lapis-graphics.service", files[f"{target}/{audio}"][1])
            self.assertIn(b"Wants=enzimos-lapis-audio.service", files[f"{target}/{graphics}"][1])
            self.assertIn(b"ExecStartPost=\n", files[f"{target}/{graphics}"][1])
            ui = f"{prefix}/installer/{prefix}/installer-ui.zst"
            payload = root / "payload.cpio"
            self.assertNotIn(ui, files)
            self.assertIn(ui, packed)
            self.assertEqual(members(payload.read_bytes())[0], packed)
            self.assertEqual(files[f"{prefix}/payload.sha256"][1],
                             f"{sha256(payload)}  payload.cpio\n".encode())
            self.assertEqual(int(files[f"{prefix}/payload.size"][1]), payload.stat().st_size)


if __name__ == "__main__":
    unittest.main()
