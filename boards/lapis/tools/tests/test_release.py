# SPDX-License-Identifier: MIT
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "installer/root/usr/lib/enzimos-lapis"))
import fresh
import install


class ReleaseTests(unittest.TestCase):
    def test_only_active_physical_networks(self):
        uid = "d1585ba9-c9e2-48f4-a4ac-b0c18c5a6b63"
        body = f"[connection]\nuuid={uid}\ntype=wifi\n[wifi-security]\npsk=fixture\n"
        self.assertIsNone(fresh.profile(body, set()))
        self.assertIsNone(fresh.profile(body.replace("type=wifi", "type=vpn"), {uid}))
        self.assertIn(b"zone=enzimos-trusted", fresh.profile(body, {uid})[1])
        custom = body.replace("type=wifi", "type=wifi\nzone=public")
        self.assertEqual(fresh.profile(custom, {uid}), (uid, custom.encode()))

    def test_offline_app_identity(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "ref").write_text("a" * 64)
            for origin, commit in (("other", "a"), ("remote", "b")):
                with patch("subprocess.check_output", side_effect=[origin, commit * 64]):
                    with self.assertRaises(RuntimeError):
                        install.verify_deployment(path, "remote", path, "ref")

    def test_defaults_are_mandatory(self):
        with TemporaryDirectory() as temp:
            with self.assertRaises(FileNotFoundError):
                fresh.desktop(Path(temp), install.put, install.chroot)
