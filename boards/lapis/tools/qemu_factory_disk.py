#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Create a sparse regular-file test disk with synthetic factory GPT and boot data."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "installer/root/usr/lib/enzimos-lapis/lapis-512gb.json"
SLOT_B = ("boot_b", "init_boot_b", "vendor_boot_b", "vbmeta_b")


def sha_region(stream, partition):
    stream.seek(partition["start_lba"] * 512)
    digest = hashlib.sha256()
    remaining = partition["size"]
    while remaining:
        block = stream.read(min(remaining, 8 * 1024**2))
        if not block:
            raise RuntimeError("Short fixture partition")
        digest.update(block)
        remaining -= len(block)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("image", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--variant", choices=("physical-slot-b", "resized", "missing-vendor-boot", "duplicate-name"))
    args = parser.parse_args()
    sys.path.insert(0, str(args.kit.resolve()))
    from lapis.gpt import ENTRY, read_gpt, tables

    image = args.image
    manifest = image.with_suffix(".factory.json")
    profile = json.loads(PROFILE.read_text())
    if not args.verify:
        if image.resolve().is_relative_to("/dev"):
            raise ValueError("The fixture must be a regular file")
        disk_size = profile["disk_bytes"]
        partitions = profile["partitions"]
        if args.variant == "resized":
            delta = 8192
            disk_size = 128 * 1024**3
            for part in partitions:
                part["start_lba"] += delta
                if part["name"] == "userdata":
                    part.update(index=32, size=96 * 1024**3)
                elif part["name"] == "ota_recovery_b":
                    part["start_lba"] = disk_size // 512 - 262144 - 2048
            partitions.append({"index": 11, "name": "", "start_lba": 2048, "size": 512,
                               "type_guid": partitions[0]["type_guid"]})
        elif args.variant == "missing-vendor-boot":
            partitions = [part for part in partitions if part["name"] != "vendor_boot_a"]
        elif args.variant == "duplicate-name":
            next(part for part in partitions if part["name"] == "vendor_boot_b")["name"] = "vendor_boot_a"
        last = disk_size // 512 - 1
        entries = bytearray(128 * 128)
        slot_attributes = ({"vbmeta_b": (15 << 48) | (1 << 56)} if args.variant == "physical-slot-b"
                           else {"vbmeta_a": (15 << 48) | (1 << 56),
                                 "vbmeta_b": (14 << 48) | (1 << 56)})
        for part in partitions:
            offset = (part["index"] - 1) * 128
            name = part["name"]
            attrs = slot_attributes.get(name, 0)
            start = part["start_lba"]
            end = start + part["size"] // 512 - 1
            ENTRY.pack_into(entries, offset, uuid.UUID(part["type_guid"]).bytes_le,
                            uuid.uuid4().bytes_le, start, end, attrs, name.encode("utf-16-le"))
        mbr = bytearray(512)
        mbr[450] = 0xee
        struct.pack_into("<II", mbr, 454, 1, last)
        mbr[510:512] = b"\x55\xaa"
        header = [b"EFI PART", 0x10000, 92, 0, 0, 1, last, 34, last - 33,
                  uuid.uuid4().bytes_le, 2, 128, 128, 0]
        primary, secondary = tables(header, entries, mbr)
        with image.open("xb") as stream:
            stream.truncate(disk_size)
            stream.write(primary)
            stream.seek(disk_size - len(secondary))
            stream.write(secondary)
            for part in partitions:
                name = part["name"]
                if name in SLOT_B or name == "misc":
                    stream.seek(part["start_lba"] * 512)
                    if name == "misc":
                        stream.write(b"boot-recovery".ljust(32, b"\0"))
                    stream.write(f"synthetic {name} fixture".encode())

    if args.variant in ("missing-vendor-boot", "duplicate-name"):
        print(f"Created {image}")
        return

    with image.open("rb") as stream:
        disk = read_gpt(stream, image.stat().st_size)
        parts = {p["name"]: p for p in disk.partitions()}
        names = SLOT_B + ("metadata", "recovery_a", "recovery_b",
                          "desktop_security_persist", "desktop_security_storage", "frp_persist")
        preserved = {name: sha_region(stream, parts[name]) for name in names}
        stream.seek(parts["misc"]["start_lba"] * 512)
        misc = stream.read(512)
    if args.verify:
        baseline = json.loads(manifest.read_text())
        if preserved != baseline["preserved"]:
            raise RuntimeError("The installed disk changed preserved factory partitions")
        if misc[:32] != bytes(32) or misc[32:].hex() != baseline["misc_tail"]:
            raise RuntimeError("Unexpected misc partition changes")
        for slot in ("a", "b"):
            if f"factory_pvmfw_{slot}" not in parts or f"pvmfw_{slot}" in parts:
                raise RuntimeError("The pvmfw GPT label was not renamed")
        if baseline.get("variant") == "physical-slot-b":
            mask = (0x1FF << 48)
            trial = (15 << 48) | (3 << 52)
            confirmed = (15 << 48) | (1 << 56)
            if (parts["vbmeta_a"]["attributes"] & mask) not in (trial, confirmed):
                raise RuntimeError("Slot A attributes differ from the trial or confirmed state")
            if parts["vbmeta_b"]["attributes"] != (14 << 48) | (1 << 56):
                raise RuntimeError("Slot B is not a successful lower-priority fallback")
            print("Slot A is eligible; slot B remains successful at priority 14.")
        print("Slot B, factory recovery data, and the misc tail were preserved.")
    else:
        with manifest.open("x") as stream:
            json.dump({"preserved": preserved, "misc_tail": misc[32:].hex(), "variant": args.variant}, stream)
        print(f"Created {image}")


if __name__ == "__main__":
    main()
