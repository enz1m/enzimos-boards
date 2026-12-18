# SPDX-License-Identifier: MIT
"""Plan a new Intel Googlebook GPT without relying on the previous OS."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import uuid
import zlib

from lapis.common import require
from lapis.gpt import ENTRY, GPT, SECTOR, decode_header, tables
from slot import read_region, read_tables, write_region, write_gpt_copy, unchanged

MODELS = ("lapis", "ruby", "moonstone")
DISK = re.compile(r"(?:nvme[0-9]+n[0-9]+|sd[a-z]+)")
FIXED = ("OEM", "RWFW-A", "RWFW-B", "pvmfw_a", "pvmfw_b",
         "desktop_security_persist", "desktop_security_storage", "frp_persist")
EXTRA = ("persist", "persist_a", "persist_b", "calibration", "calib", "factory", "frp", "vpd")
MIB = 1024**2
TEMPLATE = Path(__file__).with_name("lapis-512gb.json")


def internal(node):
    """Match the physical controller, not a removable flag or disk name alone."""
    path = node.resolve(strict=True)
    require(DISK.fullmatch(node.name) and path.name == node.name and
            (node / "removable").read_text().strip() == "0" and (node / "ro").read_text().strip() == "0"
            and (node / "queue/logical_block_size").read_text().strip() == "512",
            "Expected writable, fixed internal storage with 512-byte sectors")
    transport = False
    for parent in path.parents:
        require(not re.fullmatch(r"usb[0-9]+|thunderbolt[0-9]*|virtual", parent.name),
                "External or virtual storage cannot be the installation target")
        for flag in ("external_facing", "untrusted", "removable"):
            field = parent / flag
            if field.exists():
                require(field.read_text().strip() not in ("1", "removable"), "External storage is not supported")
        if node.name.startswith("nvme") and re.fullmatch(r"nvme[0-9]+", parent.name):
            transport = (parent / "transport").read_text().strip() == "pcie"
        if node.name.startswith("sd") and re.fullmatch(r"host[0-9]+", parent.name):
            driver = (parent / "scsi_host" / parent.name / "proc_name").read_text().strip()
            transport = driver in ("ufshcd", "ufshcd-pci", "ufshcd-pltfrm")
    require(transport, "Only internal PCIe NVMe or UFS storage is supported")
    stable = next((p.read_text().strip() for p in (node / "wwid", node / "device/wwid", node / "device/serial")
                   if p.is_file() and p.read_text().strip()), None)
    require(stable, "The internal storage has no stable identifier")
    return hashlib.sha256(f"{path}:{stable}:{(node / 'dev').read_text().strip()}".encode()).hexdigest()


def source(fd, size):
    """Validate any GPT (including duplicate/empty Linux labels) before finding reserved data."""
    last = size // SECTOR - 1
    first = read_region(fd, 0, 34 * SECTOR)
    end = read_region(fd, size - 33 * SECTOR, 33 * SECTOR)
    digest = hashlib.sha256(first + end)
    if first[512:520] != b"EFI PART" and end[-512:-504] != b"EFI PART":
        require(not any(first[n] == 0xee for n in range(450, 512, 16)) or first[510:512] != b"\x55\xaa",
                "Damaged protective GPT. Recover the partition table before erasing")
        return [], digest.hexdigest()
    a, b = decode_header(first[512:1024]), decode_header(end[-512:])
    require(a[5:7] == [1, last] and b[5:7] == [last, 1] and a[7:10] == b[7:10]
            and a[11:] == b[11:] and 0 < a[11] <= 4096 and a[12] == 128,
            "The two GPT headers disagree or have unsupported geometry")
    length = a[11] * 128
    sectors = (length + 511) // 512
    require(2 <= a[10] and a[10] + sectors <= a[7] <= a[8] < b[10] and b[10] + sectors <= last,
            "The old GPT overlaps partition data")
    entries = read_region(fd, a[10] * 512, length)
    require(zlib.crc32(entries) == a[13] and entries == read_region(fd, b[10] * 512, length),
            "The old GPT copies disagree. Cannot identify firmware data safely")
    digest.update(entries)
    rows = GPT(a, entries, first, end, size).partitions()
    previous = a[7] - 1
    for row in sorted(rows, key=lambda p: p["start_lba"]):
        require(previous < row["start_lba"] <= row["end_lba"] <= a[8], "Overlapping old GPT partitions")
        previous = row["end_lba"]
    return rows, digest.hexdigest()


@dataclass
class Plan:
    model: str
    device: str
    source_hash: str
    saved: dict
    missing: list
    gpt: GPT

    def review(self):
        return dict(device=self.device, before=self.source_hash, missing=self.missing,
                    preserved={name: data[2] for name, data in self.saved.items()})


def plan(fd, size, model, device):
    require(model in MODELS and size % SECTOR == 0 and size >= 80 * 1024**3,
            "Expected a supported Intel Googlebook with at least 80 GiB internal storage")
    old, fingerprint = source(fd, size)
    rows = json.loads(TEMPLATE.read_text())["partitions"]
    by_name = {r["name"]: r for r in rows}
    reserved = {name.lower(): name for name in FIXED + EXTRA}
    saved = {}
    for part in old:
        label = part["name"].lower()
        if label in ("factory_pvmfw_a", "factory_pvmfw_b"):
            label = label.removeprefix("factory_")
        if label not in reserved:
            continue
        name = reserved[label]
        require(name not in saved, f"Two partitions claim the same firmware data ({name})")
        offset, length = part["start_lba"] * 512, part["size"]
        require(length <= 256 * MIB and sum(v[1] for v in saved.values()) + length <= 512 * MIB,
                f"Cannot safely stage the {name} partition")
        if name in FIXED:
            require(length <= by_name[name]["size"], f"The {name} partition would be truncated")
        else:
            row = dict(index=32 + EXTRA.index(name), name=name, type_guid=by_name["userdata"]["type_guid"], size=length)
            rows.append(row)
            by_name[name] = row
        by_name[name]["partuuid"] = part["partuuid"]
        saved[name] = (offset, length, hashlib.sha256(read_region(fd, offset, length)).hexdigest())

    # Preserve the verified fixed offsets. Only userdata and the tail scale.
    last = size // 512 - 1
    tail = by_name["ota_recovery_b"]
    cursor = tail["start_lba"] = last - 32 - tail["size"] // 512
    for name in EXTRA:
        if name in by_name:
            cursor -= by_name[name]["size"] // 512
            by_name[name]["start_lba"] = cursor
    user = by_name["userdata"]
    user["size"] = (cursor - user["start_lba"]) * 512
    require(user["size"] >= 64 * 1024**3, "Too little space for the encrypted system")
    disk_id = uuid.uuid5(uuid.NAMESPACE_OID, model + device + fingerprint)
    entries = bytearray(16384)
    previous = 33
    guids = set()
    for row in sorted(rows, key=lambda p: p["start_lba"]):
        name = row["name"]
        if name.startswith("pvmfw_"):
            name = "factory_" + name
        start = row["start_lba"]
        stop = start + row["size"] // 512 - 1
        require(previous < start <= stop <= last - 33, "Invalid output partition bounds")
        previous = stop
        guid = uuid.UUID(row["partuuid"]) if "partuuid" in row else uuid.uuid5(disk_id, name)
        require(guid.int and guid not in guids, "Ambiguous firmware partition identity")
        guids.add(guid)
        ENTRY.pack_into(entries, (row["index"] - 1) * 128, uuid.UUID(row["type_guid"]).bytes_le,
                        guid.bytes_le, start, stop, 0, name.encode("utf-16-le"))
    mbr = bytearray(512)
    mbr[446:462] = bytes.fromhex("00000200eeffffff") + (1).to_bytes(4, "little") + min(last, 0xffffffff).to_bytes(4, "little")
    mbr[510:] = b"\x55\xaa"
    header = [b"EFI PART", 0x10000, 92, 0, 0, 1, last, 34, last - 33, disk_id.bytes_le, 2, 128, 128, 0]
    primary, secondary = tables(header, entries, bytes(mbr))
    return Plan(model, device, fingerprint, saved, [n for n in FIXED if n not in saved],
                GPT(header, entries, primary, secondary, size))


def apply(fd, reviewed, check):
    """Hold the caller's disk lock. Stage every preserved byte before any write."""
    size = reviewed.gpt.disk_bytes
    check()
    current = plan(fd, size, reviewed.model, reviewed.device)
    require(current.review() == reviewed.review() and current.gpt.primary == reviewed.gpt.primary
            and current.gpt.secondary == reviewed.gpt.secondary, "Disk changed after confirmation")
    staged = {}
    for name, (offset, length, digest) in current.saved.items():
        data = read_region(fd, offset, length)
        require(hashlib.sha256(data).hexdigest() == digest, f"{name} changed after review")
        staged[name] = data
    new = current.gpt
    backup = size - len(new.secondary)
    def guard():
        check()
        for offset, expected in guard.expected.items():
            require(read_region(fd, offset, len(expected)) == expected, "Disk changed during GPT replacement")
    guard.expected = {0: bytearray(read_region(fd, 0, len(new.primary))),
                      backup: bytearray(read_region(fd, backup, len(new.secondary)))}
    require(source(fd, size)[1] == reviewed.source_hash, "Disk changed before GPT replacement")
    write_gpt_copy(fd, backup, new.secondary, False, guard)
    guard()
    write_region(fd, 0, new.primary[:512])
    guard.expected[0][:512] = new.primary[:512]
    write_gpt_copy(fd, 0, new.primary, True, guard)
    unchanged(fd, new)
    # Complete relocations before clearing any previous system volumes.
    for row in sorted(new.partitions(), key=lambda p: p["name"].removeprefix("factory_") not in staged):
        name = row["name"].removeprefix("factory_")
        offset, length = row["start_lba"] * 512, row["size"]
        if name in staged and current.saved[name][:2] == (offset, length):
            require(read_region(fd, offset, length) == staged[name], f"{name} changed during installation")
            continue
        if name == "userdata":
            continue
        # Never boot stale Android slots. Clear filesystem signatures on
        # reserved system volumes without claiming to securely erase the SSD.
        if name in FIXED or name in staged or name == "misc" or name.startswith(
                ("boot_", "vbmeta_", "vendor_boot_", "init_boot_")):
            regions = [(offset, staged.get(name, b"").ljust(length, b"\0"))]
        else:
            span = min(length, MIB)
            regions = [(offset, bytes(span)), (offset + length - span, bytes(span))]
        for pos, body in regions:
            check()
            unchanged(fd, new)
            write_region(fd, pos, body)
    return read_tables(fd, size)


def profile(reviewed):
    fields = ("index", "name", "type_guid", "size", "start_lba")
    return dict(model=reviewed.model, disk_bytes=reviewed.gpt.disk_bytes,
                evidence="Installed Googlebook whole-disk plan",
                partitions=[{k: row[k] for k in fields} for row in reviewed.gpt.partitions()])


def arm(gpt):
    from slot import PRIORITY, TRIES, SUCCESS, set_attributes
    entries = bytearray(gpt.entries)
    parts = {p["name"]: p for p in gpt.partitions()}
    require(all(parts[f"vbmeta_{s}"]["attributes"] == 0 for s in "ab"), "Expected blank selectors")
    set_attributes(entries, parts["vbmeta_a"], PRIORITY | TRIES | SUCCESS, (15 << 48) | (1 << 52))
    return tables(gpt.header, entries, gpt.primary[:512])
