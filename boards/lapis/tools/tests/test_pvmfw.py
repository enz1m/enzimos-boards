# SPDX-License-Identifier: MIT
"""Regression checks for the two generations of lapis pvmfw labels."""
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] /
                       "installer/root/usr/lib/enzimos-lapis"))

from install import validate_layout
from lapis.gpt import ENTRY, SECTOR
from slot import trial_tables, vm_partition


class PvmfwLabels(unittest.TestCase):
    def part(self, name, index):
        return {"name": name, "index": index, "attributes": 0}

    def test_trial_preserves_the_successful_vm_label(self):
        for label_a in ("pvmfw_a", "factory_pvmfw_a"):
            for label_b in ("pvmfw_b", "factory_pvmfw_b"):
                with self.subTest(a=label_a, b=label_b):
                    parts = {name: self.part(name, i) for i, name in enumerate(
                        (label_a, label_b, "vbmeta_a", "vbmeta_b"), 1)}
                    parts["vbmeta_a"]["attributes"] = (15 << 48) | (1 << 56)
                    entries = bytearray(4 * ENTRY.size)
                    for i, name in enumerate(parts):
                        struct.pack_into("<72s", entries, i * ENTRY.size + 56,
                                         name.encode("utf-16-le"))
                    gpt = type("Gpt", (), {"entries": entries, "header": (), "primary": bytes(SECTOR)})
                    with patch("slot.tables", side_effect=lambda _, table, mbr: bytes(table)):
                        updated = trial_tables(gpt, parts, "b")
                    for i, slot in enumerate(("a", "b")):
                        name, = struct.unpack_from("<72s", updated, i * ENTRY.size + 56)
                        self.assertEqual(name.decode("utf-16-le").rstrip("\0"), label_a if slot == "a" else "factory_pvmfw_b")
                    self.assertEqual(entries[56:128].decode("utf-16-le").rstrip("\0"), label_a)

    def test_reinstalled_label_still_requires_the_factory_type(self):
        parts = {"factory_pvmfw_a": {"name": "factory_pvmfw_a", "type_guid": "wrong"}}
        with self.assertRaisesRegex(RuntimeError, "Unexpected type GUID for factory_pvmfw_a"):
            validate_layout(parts)

    def test_missing_and_conflicting_labels_are_refused(self):
        with self.assertRaisesRegex(RuntimeError, "Missing partition pvmfw_a"):
            vm_partition({}, "a")
        with self.assertRaisesRegex(RuntimeError, "Conflicting pvmfw_a and factory_pvmfw_a"):
            vm_partition({name: self.part(name, i) for i, name in
                          enumerate(("pvmfw_a", "factory_pvmfw_a"), 1)}, "a")


if __name__ == "__main__":
    unittest.main()
