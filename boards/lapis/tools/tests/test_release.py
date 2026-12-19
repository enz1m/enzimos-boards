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
import update_runtime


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

    def test_verify_packages_gate(self):
        from subprocess import CompletedProcess

        installed = "enzimos-desktop-runtime\nenzimos-native-policy\nenzimos-native-runtime\nlinux\n"
        clean_out = (
            "backup file: enzimos-desktop-runtime: /etc/pam.d/enzimos-lock (SHA256 checksum mismatch)\n"
            "enzimos-desktop-runtime: 841 total files, 0 altered files\n"
            "enzimos-native-policy: 208 total files, 1 altered file\n"
            "enzimos-native-runtime: 78 total files, 0 altered files\n"
        )
        clean_err = "warning: enzimos-native-policy: /etc/polkit-1/rules.d (GID mismatch)\n"
        with (patch.object(update_runtime.subprocess, "check_output", return_value=installed),
              patch.object(update_runtime.subprocess, "run",
                           return_value=CompletedProcess([], 1, clean_out, clean_err))):
            update_runtime.verify_packages(Path("/mnt"))

        bad_out = (
            "enzimos-desktop-runtime: 841 total files, 1 altered file\n"
            "enzimos-native-policy: 208 total files, 0 altered files\n"
            "enzimos-native-runtime: 78 total files, 0 altered files\n"
        )
        bad_err = "warning: enzimos-desktop-runtime: /usr/lib/enzimos-desktop/bin/enzimos-shell (SHA256 checksum mismatch)\n"
        with (patch.object(update_runtime.subprocess, "check_output", return_value=installed),
              patch.object(update_runtime.subprocess, "run",
                           return_value=CompletedProcess([], 1, bad_out, bad_err))):
            with self.assertRaisesRegex(ValueError, "integrity mismatches"):
                update_runtime.verify_packages(Path("/mnt"))

    def test_stage_hooks_exclude_npu_firmware_updates(self):
        import fnmatch

        def matches_path_trigger(hook_text, paths):
            targets = []
            in_path = False
            for raw in hook_text.splitlines():
                line = raw.strip()
                if line == "[Trigger]":
                    in_path = False
                elif line == "Type = Path":
                    in_path = True
                elif in_path and line.startswith("Target = "):
                    targets.append(line.split("=", 1)[1].strip())
            # Match libalpm's reverse-order Target evaluation: last matching rule wins.
            for path in paths:
                matched = False
                for pattern in targets:
                    if pattern.startswith("!"):
                        if fnmatch.fnmatch(path, pattern[1:]):
                            matched = False
                    elif fnmatch.fnmatch(path, pattern):
                        matched = True
                if matched:
                    return True
            return False

        vpu_only = [
            "usr/lib/firmware/",
            "usr/lib/firmware/updates/",
            "usr/lib/firmware/updates/intel/",
            "usr/lib/firmware/updates/intel/vpu/",
            "usr/lib/firmware/updates/intel/vpu/vpu_50xx_v1.bin",
            "usr/lib/libze_intel_npu.so.1.39.1",
        ]
        sibling_fw = ["usr/lib/firmware/iwlwifi-bz-b0-fm-c0.ucode.zst"]
        microcode = ["usr/lib/firmware/intel-ucode/06-cc-00"]

        hooks = ROOT / "republisher/hooks"
        for name in ("00-enzimos-lapis-stage.hook", "zz-enzimos-lapis-stage.hook"):
            text = (hooks / name).read_text()
            self.assertFalse(matches_path_trigger(text, vpu_only), name)
            self.assertTrue(matches_path_trigger(text, sibling_fw), name)
            self.assertTrue(matches_path_trigger(text, microcode), name)
            self.assertTrue(matches_path_trigger(text, vpu_only + sibling_fw), name)

    def test_first_boot_ai_marker_follows_unit_presence(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            unit = root / "usr/lib/systemd/system/enzimos-ai-hardware-setup.service"
            marker = root / "etc/enzimos/ai-components-first-boot.json"
            # Absent unit -> no marker written.
            install.write_ai_first_boot_marker(root)
            self.assertFalse(marker.exists())
            # Present unit -> marker lists all three Intel OpenVINO components.
            unit.parent.mkdir(parents=True, exist_ok=True)
            unit.write_text("[Unit]\nDescription=test\n")
            install.write_ai_first_boot_marker(root)
            self.assertEqual(
                marker.read_text(),
                '["enzimos-openvino","enzimos-openvino-gpu","enzimos-openvino-npu"]\n',
            )
