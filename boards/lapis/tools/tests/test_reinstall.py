# SPDX-License-Identifier: MIT
"""Reinstall admission on the observed Lapis and installer-produced Ruby disks."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "installer/root/usr/lib/enzimos-lapis"))
import factory
import install
from lapis.gpt import ENTRY, read_gpt, tables
from slot import SUCCESS, trial_tables, slot_state

SIZE = 512110190592
LUKS = "11111111-2222-4333-8444-555555555555"


def layout(model, both):
    if model == "lapis":
        # Both GPT entry arrays agreed. Device and partition UUIDs were
        # deliberately omitted from the capture and are regenerated below.
        path = Path(__file__).parent / "fixtures/lapis-installed-512.json"
        return json.loads(path.read_text())["partitions"]
    rows = factory.reference(model, SIZE)["partitions"]
    for row in rows:
        name = row["name"]
        if name == "pvmfw_b" or (both and name == "pvmfw_a"):
            row["name"] = "factory_" + name
        row["attributes"] = {"vbmeta_b": SUCCESS | (15 << 48), "vbmeta_a": SUCCESS | (14 << 48)}.get(name, 0)
    return rows


def disk_gpt(rows):
    last = SIZE // 512 - 1
    header = [b"EFI PART", 0x10000, 92, 0, 0, 1, last, 34, last - 33, uuid.uuid4().bytes_le, 2, 128, 128, 0]
    entries = bytearray(16384)
    for row in rows:
        start = row["start_lba"]
        ENTRY.pack_into(entries, (row["index"] - 1) * 128, uuid.UUID(row["type_guid"]).bytes_le,
                        uuid.uuid4().bytes_le, start, start + row["size"] // 512 - 1,
                        row["attributes"], row["name"].encode("utf-16-le"))
    primary, backup = tables(header, entries, bytes(510) + b"\x55\xaa")
    with tempfile.TemporaryFile() as disk:
        disk.write(primary)
        disk.seek(SIZE - len(backup))
        disk.write(backup)
        return read_gpt(disk, SIZE)


def boot_data(parts, model):
    blocks = {}
    for name, row in parts.items():
        data = bytearray(16384)
        role, _, slot = name.rpartition("_")
        if name == "userdata":
            data[:8] = b"LUKS\xba\xbe\x00\x02"
            data[24:31] = b"enzimOS"
            data[168:204] = LUKS.encode()
        elif role in ("boot", "vendor_boot"):
            marker = f"enzimos.lapis-slot-{slot}={LUKS}"
            root = "enzimos-root"
            if model == "lapis" and slot == "b":
                marker = "enzimos.lapis-slot=b:" + "1" * 32
                root = "enzimos-lapis-" + "1" * 32
            if model == "ruby":
                marker = "enzimos.googlebook=ruby " + marker
            cmd = f"{marker} root=/dev/mapper/enzimos-crypt rootfstype=btrfs rootflags=subvol={root}".encode()
            offset = 44 if role == "boot" else 28
            data[offset:offset+len(cmd)] = cmd
        struct.pack_into(">Q", data, len(data) - 52, 8192)
        blocks[row["start_lba"] * 512] = bytes(data)
    return blocks


class Reinstall(unittest.TestCase):
    def test_reinstall_keeps_the_successful_slot(self):
        for model, both, trial in (("lapis", True, "b"), ("ruby", False, "a"), ("ruby", True, "a")):
            with self.subTest(model=model, both=both):
                gpt = disk_gpt(layout(model, both))
                target = install.Target(Path("/dev/null"), "1", SIZE, gpt, model)
                self.assertEqual(target.trial, trial)
                parts = target.parts
                blocks = boot_data(parts, model)

                def read(fd, pos, size):
                    return blocks[pos]

                def bindings(board, key, data, installed):
                    slot = "a" if data is blocks[parts["vbmeta_a"]["start_lba"] * 512] else "b"
                    self.assertEqual(installed, slot == "b" or both)
                    signed = {}
                    for role in ("boot", "init_boot", "vendor_boot") + (() if installed else ("pvmfw",)):
                        body = blocks[parts[f"{role}_{slot}"]["start_lba"] * 512]
                        signed[role] = SimpleNamespace(hash_algorithm="sha256", salt=b"", image_size=8192,
                                                       digest=hashlib.sha256(body[:8192]).digest())
                    return signed

                with patch.object(factory, "read_region", read), patch.object(factory, "bindings", bindings), \
                     patch.object(factory, "check_header", return_value=True):
                    digest = factory.review_boot(0, gpt, model)
                    self.assertEqual(len(digest), 64)
                    with self.assertRaisesRegex(RuntimeError, "new encrypted volume"):
                        factory.check_slots(0, parts, model, SIZE, new_luks="wrong")
                    blocks[parts["userdata"]["start_lba"] * 512] = bytes(4096)
                    with self.assertRaisesRegex(RuntimeError, "encrypted volume"):
                        factory.check_slots(0, parts, model, SIZE)
                primary, _ = trial_tables(gpt, parts, trial)
                for slot in "ab":
                    offset = 1024 + (parts[f"vbmeta_{slot}"]["index"] - 1) * 128
                    state = slot_state(ENTRY.unpack_from(primary, offset)[4])
                    self.assertEqual(state["successful"], slot != trial)
                    self.assertEqual(state["tries"], int(slot == trial))

    def test_legacy_boundaries_must_match_as_a_pair_on_lapis_only(self):
        rows = layout("lapis", True)
        with self.assertRaisesRegex(RuntimeError, "size in bytes"):
            factory.check_layout("ruby", disk_gpt(rows), installed=True)
        for index, key, delta in ((0, "size", -512), (9, "start_lba", 1)):
            rows = layout("lapis", True)
            rows[index][key] += delta
            with self.assertRaisesRegex(RuntimeError, "Partition"):
                factory.check_layout("lapis", disk_gpt(rows), installed=True)
        with self.assertRaisesRegex(RuntimeError, "installed boot labels"):
            factory.check_layout("lapis", disk_gpt(layout("lapis", True)))

    def test_wrong_board_slot_or_volume_is_refused(self):
        line = f"enzimos.googlebook=ruby enzimos.lapis-slot-a={LUKS} root=/dev/mapper/enzimos-crypt "
        cmd = (line + "rootfstype=btrfs rootflags=subvol=enzimos-root").encode()
        for model, slot, root in (("lapis", "a", LUKS), ("ruby", "b", LUKS), ("ruby", "a", "other")):
            with self.assertRaises(RuntimeError):
                factory.installed_command(model, slot, cmd, root)

    def test_refusal_shows_mismatch_and_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(install, "STATE", Path(tmp)), \
                patch.object(install, "live"), patch.object(install, "board", return_value="ruby"), \
                patch.object(install, "discover", side_effect=RuntimeError("Partition 1 (userdata) size differs")):
            install.probe()
            reason = json.loads((Path(tmp) / "refusal.json").read_text())["reason"]
            self.assertIn("userdata", reason)
            self.assertIn("googlebook-diagnostics", reason)
