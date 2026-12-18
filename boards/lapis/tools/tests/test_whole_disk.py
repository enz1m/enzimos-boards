# SPDX-License-Identifier: MIT
"""Only regular sparse files. Never open a host block device."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_reinstall import SIZE, disk_gpt, layout
import factory
import install
import slot
import whole_disk as wd


class WholeDisk(unittest.TestCase):
    def disk(self, rows=None, size=SIZE):
        stream = tempfile.TemporaryFile()
        self.addCleanup(stream.close)
        stream.truncate(size)
        if rows:
            gpt = disk_gpt(rows)
            os.pwrite(stream.fileno(), gpt.primary, 0)
            os.pwrite(stream.fileno(), gpt.secondary, size - len(gpt.secondary))
        return stream.fileno()

    def test_owner_dump_factory_and_ruby_install(self):
        for model in ("lapis", "ruby"):
            stock = [dict(p, attributes=0) for p in factory.reference(model, SIZE)["partitions"]]
            for rows in (stock, layout(model, True)):
                with self.subTest(model=model, label=rows[20]["name"]):
                    fd = self.disk(rows)
                    plan = wd.plan(fd, SIZE, model, "internal")
                    self.assertFalse(plan.missing)
                    self.assertEqual(set(plan.saved), set(wd.FIXED))
                    if model == "lapis" and rows != stock:
                        wd.apply(fd, plan, lambda: None)
                        slot.unchanged(fd, plan.gpt)

    def test_empty_256_and_512(self):
        for model in wd.MODELS:
            for size in (256060514304, SIZE):
                fd = self.disk(size=size)
                plan = wd.plan(fd, size, model, "disk")
                self.assertEqual(plan.missing, list(wd.FIXED))
                a, b = wd.arm(plan.gpt)
                os.pwrite(fd, a, 0)
                os.pwrite(fd, b, size - len(b))
                armed = slot.read_tables(fd, size)
                with patch.object(factory, "reference", return_value=wd.profile(plan)):
                    factory.check_layout(model, armed, installed=True)
                parts = {p["name"]: p for p in armed.partitions()}
                self.assertEqual(parts["vbmeta_a"]["attributes"], (15 << 48) | (1 << 52))
                self.assertEqual(parts["vbmeta_b"]["attributes"], 0)
                self.assertEqual(parts["ota_recovery_b"]["end_lba"], size // 512 - 34)
                self.assertGreater(parts["userdata"]["size"], 64 * 1024**3)

    def test_linux_and_relocated_firmware(self):
        rows = [dict(index=i, name=label, start_lba=2048*i, size=wd.MIB,
                     attributes=0, type_guid=install.LINUX_DATA)
                for i, label in enumerate(("Fedora", "swap", "persist", "frp_persist"), 1)]
        fd = self.disk(rows)
        os.pwrite(fd, b"unit calibration", 3 * wd.MIB)
        os.pwrite(fd, b"security", 4 * wd.MIB)
        plan = wd.plan(fd, SIZE, "moonstone", "disk")
        self.assertIn("desktop_security_persist", plan.review()["missing"])
        gpt = wd.apply(fd, plan, lambda: None)
        parts = {p["name"]: p for p in gpt.partitions()}
        self.assertNotIn("Fedora", parts)
        for label, data in (("persist", b"unit calibration"), ("frp_persist", b"security")):
            self.assertEqual(os.pread(fd, len(data), parts[label]["start_lba"] * 512), data)

    def test_drift_board_and_size(self):
        fd = self.disk()
        for size, model in ((SIZE, "unknown"), (128, "lapis")):
            with self.assertRaises(RuntimeError):
                wd.plan(fd, size, model, "disk")
        plan = wd.plan(fd, SIZE, "ruby", "disk")
        target = install.Target(Path("/dev/test"), "1", SIZE, plan.gpt, "ruby", plan)
        with patch.object(install, "board", return_value="lapis"), self.assertRaises(RuntimeError):
            wd.apply(fd, plan, lambda: install.check_device(fd, target))
        os.pwrite(fd, b"changed", 0)
        with self.assertRaisesRegex(RuntimeError, "changed"):
            wd.apply(fd, plan, lambda: None)
        self.assertEqual(os.pread(fd, 7, 0), b"changed")
        self.assertEqual(os.pread(fd, 512, SIZE - 512), bytes(512))

    def test_transport(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bus in ("pci0000:00", "usb1"):
                node = Path(tmp, bus, "nvme", "nvme0", "nvme0n1")
                (node / "queue").mkdir(parents=True)
                for name, value in (("dev", "259:0"), ("ro", "0"), ("queue/logical_block_size", "512"),
                                    ("removable", "0"), ("wwid", "test"), ("../transport", "pcie")):
                    (node / name).write_text(value)
                if bus.startswith("pci"):
                    self.assertTrue(wd.internal(node))
                    (node / "removable").write_text("1")
                with self.assertRaises(RuntimeError):
                    wd.internal(node)
