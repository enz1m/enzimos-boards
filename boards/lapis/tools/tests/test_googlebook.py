# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_live
import googlebook
from lapis.cpio import archive, members

sys.path.insert(0, str(googlebook.SHARED))
import diagnostics
import install


class Googlebook(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sys = self.root / "sys"
        self.dmi = self.sys / "class/dmi/id"
        self.dmi.mkdir(parents=True)
        self.acpi = self.sys / "bus/acpi/devices/GOOG0005:00"
        self.acpi.mkdir(parents=True)
        (self.sys / "bus/platform/devices").mkdir(parents=True)
        (self.dmi / "sys_vendor").write_text("Google\n")

    def detect(self, product, firmware):
        (self.dmi / "board_name").write_text(product + "\n")
        (self.dmi / "product_name").write_text(product + "\n")
        (self.dmi / "bios_version").write_text(firmware + "\n")
        return subprocess.run(["bash", googlebook.SHARED / "detect.sh", self.sys],
                              capture_output=True, text=True).stdout.strip()

    def test_variant_and_firmware_must_agree(self):
        self.assertEqual(self.detect("Lapis", "Google_Lapis.16650.184.0"), "lapis")
        self.assertEqual(self.detect("Moonstone", "Google_Moonstone.16650.163.0"), "moonstone")
        self.assertEqual(self.detect("Ruby", "Google_Ruby.16650.143.0"), "ruby")
        self.assertFalse(self.detect("Ruby", "Google_Lapis.16650.184.0"))
        self.assertFalse(self.detect("Fatcat", "Google_Ruby.16650.143.0"))
        self.assertFalse(self.detect("Mica", "Google_Mica.1"))
        self.detect("Lapis", "Google_Lapis.16650.184.0")
        (self.dmi / "board_name").write_text("Moonstone")
        self.assertNotEqual(subprocess.run(["bash", googlebook.SHARED / "detect.sh", self.sys]).returncode, 0)
        self.acpi.rmdir()
        self.assertFalse(self.detect("Ruby", "Google_Ruby.16650.143.0"))
        (self.sys / "firmware/coreboot").mkdir(parents=True)
        self.assertFalse(self.detect("Ruby", "Google_Ruby.16650.143.0"))
        self.acpi.mkdir()
        platform = self.sys / "bus/platform/devices/GOOG0016:00"
        platform.mkdir()
        for field, value in (("fwid", "Google_Ruby.1"), ("frid", "Google_Ruby.1"), ("hwid", "RUBY SKU")):
            (platform / field).write_text(value)
            self.assertFalse(self.detect("Lapis", "Google_Lapis.16650.184.0"))
            (platform / field).unlink()
        (self.sys / "firmware/efi").mkdir()
        self.assertFalse(self.detect("Lapis", "Google_Lapis.16650.184.0"))
        (self.sys / "firmware/efi").rmdir()
        (self.dmi / "sys_vendor").write_text("Other")
        self.assertFalse(self.detect("Lapis", "Google_Lapis.16650.184.0"))

    def test_install_rechecks_hardware_before_writes(self):
        script = (googlebook.SHARED / "detect.sh").read_text()
        (self.root / "detect.sh").write_text(script.replace("/sys}", str(self.sys) + "}"))
        with patch.object(install, "HERE", self.root):
            self.detect("Lapis", "Google_Lapis.16650.184.0")
            install.board()
            for model in ("Ruby", "Moonstone", "Unknown"):
                self.detect(model, f"Google_{model}.16650.143.0")
                with self.assertRaisesRegex(RuntimeError, "preview-only"):
                    install.board()

    def test_installer_media_stays_in_demo_mode(self):
        stock = self.root / "stock"
        stock.touch()
        image = self.root / "live"
        files, _ = build_live.stage_initrd(stock, image, archive, None, None)
        gate = "etc/systemd/system/initrd-switch-root.service.d/50-require-preview.conf"
        self.assertIn(b"AssertPathExists=!/sysroot/etc/sudoers.d/enzimos-live", files[gate][1])
        base = self.root / "usr/lib/enzimos-lapis"
        for name, (mode, body) in members(image.read_bytes())[0].items():
            if mode & 0o100000:
                path = self.root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
        for script in ("live", "installer"):
            body = (build_live.ROOT / script / "stage.sh").read_text()
            for path in ("/usr/lib/enzimos-lapis", "/sysroot", "/run", "/dev/disk"):
                body = body.replace(path, str(self.root) + path)
            body = body.replace("/sys/bus/pci/", str(self.sys) + "/bus/pci/")
            body = body.replace('"$base/detect.sh"', f'"$base/detect.sh" "{self.sys}"')
            (base / (script + "-stage.sh")).write_text(body)
        (base / "live-stage.sh").rename(base / "preview-stage.sh")
        (self.root / "run").mkdir()
        self.detect("Ruby", "Google_Lapis.1")
        result = subprocess.run(["bash", base / "installer-stage.sh"])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("identification failed", (self.root / "run/installer-error").read_text())
        self.assertFalse((self.root / "run/installer-ready").exists())
        for name in ("Moonstone", "Ruby", "Lapis", "Unknown"):
            self.detect(name, f"Google_{name}.16650.143.0")
            root = self.root / "sysroot"
            (root / "usr/share/enzimos-installer-ui").mkdir(parents=True, exist_ok=True)
            grants = root / "etc/sudoers.d/enzimos-live"
            grants.parent.mkdir(parents=True, exist_ok=True)
            grants.write_text("stock grant")
            helpers = root / "usr/lib/enzimos-installer"
            helpers.mkdir(parents=True, exist_ok=True)
            for binary in ("ui-install.sh", "enzimos-installer-native", "enzimos-install.sh",
                           "enzimos-installer-package-worker", "live-select.sh"):
                (helpers / binary).write_text("stock")
            stage = "installer-stage.sh" if name in ("Moonstone", "Ruby") else "preview-stage.sh"
            subprocess.run(["bash", base / stage], check=True)
            self.assertFalse(grants.exists())
            power = grants.parent / "enzimos-lapis-power"
            self.assertNotIn("ui-install", power.read_text())
            self.assertEqual(list(helpers.iterdir()), [helpers / "live-select.sh"])
            self.assertNotIn("native", (helpers / "live-select.sh").read_text())
            root.rename(self.root / name)
            root = self.root / name
            if stage == "preview-stage.sh":
                continue
            self.assertTrue((self.root / "run/installer-ready").exists())
            (self.root / "run/installer-ready").unlink()
            profile = json.loads((root / "etc/enzimos-googlebook.json").read_text())
            self.assertEqual(profile, googlebook.PREVIEWS[name.lower()])
            conf = (root / "etc/modprobe.d/90-googlebook.conf").read_text()
            self.assertEqual("enable_psr=0" in conf, name == "Moonstone")
            self.assertIn("blacklist snd_sof_pci_intel_ptl", conf)
            self.assertIn(profile["topology"], conf)
            self.assertFalse((root / "etc/modprobe.d/90-lapis.conf").exists())
            self.assertFalse((root / "usr/lib/enzimos-lapis/install.py").exists())
            service = root / "etc/systemd/system/enzimos-installer-ui.service.d/20-preview.conf"
            self.assertIn("--demo", service.read_text())

    def test_diagnostics_drop_free_text(self):
        self.detect("Ruby", "Google_Ruby.private")
        (self.dmi / "board_name").write_text("private")
        (self.root / "asound").mkdir()
        (self.root / "asound/cards").write_text(" 0 [private ]: sof-rt5682")
        data = {"lspci": "00:02.0 0300: 8086:b090 (private)",
                "lsusb": "Bus 001 Device 006: ID 18d1:5402 private",
                "dmesg": "xe private\nprofile private"}
        with patch.object(diagnostics, "command", lambda cmd, *_: data[cmd]):
            result = diagnostics.summary(self.sys, self.root)
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result["usb_ids"], ["18d1:5402"])
        self.assertEqual(result["pci_ids"], ["8086:b090"])
        self.assertEqual(result["errors_by_tag"]["xe"], 1)
        self.assertEqual(result["audio_card_count"], 1)

    def test_bad_hardware_text_never_exposes_paths(self):
        for path in ("class/dmi/id/board_name", "class/dmi/id/bios_version",
                     "class/chromeos/cros_ec/lightbar/num_segments", "asound/cards"):
            field = self.sys / path
            field.parent.mkdir(parents=True, exist_ok=True)
            field.write_bytes(b"/private/path\xff")
        source = (googlebook.SHARED / "diagnostics.py").read_text()
        script = self.root / "private-script.py"
        fixture = f"Path({str(self.sys)!r})"
        script.write_text(source.replace('Path("/sys")', fixture).replace('Path("/proc")', fixture)
                          .replace("result = subprocess.run(args,", "result = subprocess.run(['/usr/bin/printf', r'\\377'],"))
        result = subprocess.run([sys.executable, "-I", script], capture_output=True, check=True)
        self.assertEqual(result.stderr, b"")
        self.assertNotIn(b"/", result.stdout)
        data = json.loads(result.stdout)
        for key in ("board", "firmware", "four_segment_lightbar", "audio_card_count",
                    "audio_tags", "pci_ids", "usb_ids", "error_lines"):
            self.assertEqual(data[key], "unreadable")
