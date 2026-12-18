# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_live
import googlebook
from lapis.cpio import archive, members
from lapis.gpt import ENTRY, read_gpt, tables

sys.path.insert(0, str(googlebook.SHARED))
import diagnostics
import install
import factory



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
            for model in ("Ruby", "Moonstone"):
                self.detect(model, f"Google_{model}.16650.143.0")
                self.assertEqual(install.board(), model.lower())
            self.detect("Unknown", "Google_Unknown.1")
            with self.assertRaisesRegex(RuntimeError, "identity"):
                install.board()

    def test_only_verified_installers_reach_payload_and_preview_stays_in_demo_mode(self):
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
            result = subprocess.run(["bash", base / "installer-stage.sh"])
            self.assertNotEqual(result.returncode, 0)
            reason = "identification failed" if name == "Unknown" else "payload partition missing"
            self.assertIn(reason, (self.root / "run/installer-error").read_text())
            self.assertFalse((self.root / "run/installer-ready").exists())
            subprocess.run(["bash", base / "preview-stage.sh"], check=True)
            self.assertFalse(grants.exists())
            power = grants.parent / "enzimos-lapis-power"
            self.assertNotIn("ui-install", power.read_text())
            self.assertEqual(list(helpers.iterdir()), [helpers / "live-select.sh"])
            self.assertNotIn("native", (helpers / "live-select.sh").read_text())
            root.rename(self.root / name)
            root = self.root / name
            if name not in ("Moonstone", "Ruby"):
                continue
            profile = json.loads((root / "etc/enzimos-googlebook.json").read_text())
            self.assertEqual(profile, googlebook.PROFILES[name.lower()])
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
        data = {"lsblk": None, "lspci": "00:02.0 0300: 8086:b090 (private)",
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

    def test_exact_factory_layouts_and_installed_labels(self):
        template = (factory.HERE / "lapis-512gb.json").read_text()
        for name in ("lapis", "moonstone", "ruby"):
            for size in (256060514304, 512110190592):
                gpt = Mock(disk_bytes=size)
                rows = json.loads(template)["partitions"]
                gpt.partitions.return_value = rows
                for part in rows:
                    part["partuuid"] = f"00000000-0000-0000-0000-{part['index']:012d}"
                    if size == 256060514304:
                        if part["name"] == "userdata":
                            part["size"] = 242370289152
                        if part["name"] == "ota_recovery_b":
                            part["start_lba"] -= 500097024
                if name == "moonstone" or size != 512110190592:
                    with self.assertRaisesRegex(RuntimeError, factory.UNCONFIRMED):
                        factory.check_layout(name, gpt)
                    continue
                factory.check_layout(name, gpt)
                # Pass the same entries through the actual dual-table parser on
                # a sparse disk, then damage only the backup entry array.
                last = size // 512 - 1
                header = [b"EFI PART", 0x10000, 92, 0, 0, 1, last, 34, last - 33,
                          uuid.uuid4().bytes_le, 2, 128, 128, 0]
                entries = bytearray(16384)
                for part in rows:
                    start = part["start_lba"]
                    ENTRY.pack_into(entries, (part["index"] - 1) * 128,
                                    uuid.UUID(part["type_guid"]).bytes_le,
                                    uuid.UUID(part["partuuid"]).bytes_le, start,
                                    start + part["size"] // 512 - 1, 0,
                                    part["name"].encode("utf-16-le"))
                primary, backup = tables(header, entries, bytes(510) + b"\x55\xaa")
                with tempfile.TemporaryFile() as disk:
                    disk.write(primary)
                    disk.seek(size - len(backup))
                    disk.write(backup)
                    parsed = read_gpt(disk, size)
                    factory.check_layout(name, parsed)
                    disk.seek(size - len(backup))
                    disk.write(b"\x00")
                    with self.assertRaises(RuntimeError):
                        read_gpt(disk, size)
                for part in rows:
                    for field in ("index", "name", "type_guid", "start_lba", "size"):
                        old = part[field]
                        part[field] = None
                        with self.assertRaises(RuntimeError):
                            factory.check_layout(name, gpt)
                        part[field] = old
                for part in rows:
                    if part["name"].startswith("pvmfw_"):
                        part["name"] = "factory_" + part["name"]
                with self.assertRaises(RuntimeError):
                    factory.check_layout(name, gpt)
                factory.check_layout(name, gpt, installed=True)
                rows.pop()
                with self.assertRaises(RuntimeError):
                    factory.check_layout(name, gpt, installed=True)

    def test_only_the_lower_priority_slot_can_be_written(self):
        for a, b, slot in ((15, 0, "b"), (0, 15, "a"), (14, 15, "a"), (15, 14, "b")):
            parts = {f"vbmeta_{name}": {"attributes": (priority << 48) | ((1 << 56) if priority else 0)}
                     for name, priority in zip("ab", (a, b))}
            self.assertEqual(factory.inactive(parts), slot)
            for bad in (0, (1 << 52) | (15 << 48), (15 << 48) | (1 << 56)):
                for row in parts.values():
                    row["attributes"] = bad
                with self.assertRaises(RuntimeError):
                    factory.inactive(parts)

    def test_reject_empty_or_out_of_bounds_android_images(self):
        for role in factory.ROLES:
            image = bytearray(8192)
            if role == "vbmeta":
                struct.pack_into(">4sIIQQ", image, 0, b"AVB0", 1, 0, 64, 64)
            elif role == "vendor_boot":
                struct.pack_into("<8sII", image, 0, b"VNDRBOOT", 4, 4096)
                struct.pack_into("<I", image, 2096, 2128)
            else:
                struct.pack_into("<8sIIII", image, 0, b"ANDROID!", int(role == "boot"),
                                 int(role == "init_boot"), 0, 1584)
                struct.pack_into("<I", image, 40, 4)
            self.assertFalse(factory.check_header(role, image))
            self.assertFalse(factory.check_header(role, image[:-1]))

    def test_first_boot_identity_is_mandatory(self):
        import runpy
        verify = runpy.run_path(str(build_live.ROOT / "installer/target/usr/lib/enzimos-lapis/identity.py"))["verify"]
        confirm = runpy.run_path(str(factory.HERE / "confirm-slot.py"))["verify_identity"]
        (self.root / "detect.sh").write_text('echo ruby')
        trial = dict(model="ruby", slot="b", luks="test")
        (self.root / "trial.json").write_text(json.dumps(trial))
        tokens = ["enzimos.googlebook=ruby", "enzimos.lapis-slot-b=test"]
        for marker in (None, "lapis", "ruby"):
            if marker:
                (self.root / "installed-board").write_text(marker)
            if marker == "ruby":
                self.assertEqual(verify(self.root, self.root, tokens), marker)
                self.assertEqual(confirm(trial, tokens, self.root), ("ruby", "b", False))
                tokens.pop(0)
            with self.assertRaises((OSError, RuntimeError)):
                verify(self.root, self.root, tokens)
            with self.assertRaises((OSError, RuntimeError)):
                confirm(trial, tokens, self.root)

    def test_update_refuses_relocated_partition_before_writing(self):
        import runpy
        publish = runpy.run_path(str(build_live.ROOT / "republisher/slots.py"))["publish"]
        review = Mock(primary=b"old", secondary=b"old")
        changed = Mock(primary=b"new", secondary=b"new")
        with patch("slot.read_tables", return_value=changed), patch("os.pwrite") as write:
            with self.assertRaisesRegex(RuntimeError, "GPT changed"):
                publish(0, review, "a", {}, None, None, None, None)
            write.assert_not_called()

    def test_geometry_drops_nonfactory_identifiers(self):
        row = dict(partn=1, start=2048, size=8192, partlabel="private", parttype="private")
        disk = {"name": "nvme0n1", "size": 512110190592, "log-sec": 512, "children": [row]}
        result = diagnostics.geometry(json.dumps({"blockdevices": [disk]}))
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result["partitions"][0]["start_lba"], 2048)
        self.assertEqual(diagnostics.geometry(None), "unreadable")

    def test_drift_after_loader_check_and_between_writes(self):
        import runpy
        publish = runpy.run_path(str(build_live.ROOT / "republisher/slots.py"))["publish"]
        from hashlib import sha256
        images = {}
        entries = []
        for n, role in enumerate(factory.ROLES):
            images[role] = self.root / role
            images[role].write_bytes(b"candidate")
            for slot in "ab":
                entries.append(dict(name=f"{role}_{slot}", start_lba=64 + n, size=9,
                                    type_guid=install.ANDROID_VBMETA if role == "vbmeta" else install.LINUX_DATA,
                                    attributes=((15 << 48) | (1 << 56)) if slot == "a" else 0))
        review = Mock(primary=b"original", secondary=b"original")
        review.partitions.return_value = entries
        for cut, count in (("validated", 0), ("before-init_boot", 1)):
            changed = Mock(primary=review.primary, secondary=review.secondary)
            def checkpoint(phase):
                if phase == cut:
                    changed.primary = b"relocated"
            with patch("slot.read_tables", return_value=changed), patch.dict(publish.__globals__, {
                "validate_images": lambda *_: {role: sha256(b"candidate").hexdigest() for role in images},
                "load_fixture": lambda *_: "", "write_region": (write := Mock()),
                "read_region": lambda *_: b"candidate",
            }):
                with self.assertRaisesRegex(RuntimeError, "GPT changed"):
                    publish(0, review, "a", images, None, None, None, checkpoint)
                self.assertEqual(write.call_count, count)

    def test_change_during_backup_gpt_stops_before_next_sector(self):
        import os
        import slot
        primary = bytes(34 * 512)
        backup = bytes(33 * 512)
        size = 1024 * 1024
        original = Mock(disk_bytes=size, primary=primary, secondary=backup)
        with tempfile.TemporaryFile() as disk:
            disk.truncate(size)
            fd = disk.fileno()
            writes = []
            def change_primary(handle, offset, data):
                writes.append(offset)
                os.pwrite(handle, data, offset)
                os.pwrite(handle, b"changed", 1024)
            with patch.object(slot, "read_tables", return_value=original), patch.object(
                    slot, "write_region", side_effect=change_primary):
                with self.assertRaisesRegex(RuntimeError, "during publication"):
                    slot.publish_tables(fd, original, primary, bytes([1]) * len(backup))
            self.assertEqual(writes, [size - len(backup)])
