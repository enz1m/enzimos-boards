# SPDX-License-Identifier: MIT
"""Depthcharge slot attributes and durable publication of the two GPT copies."""
import hashlib
import os
import struct

from lapis.common import require
from lapis.gpt import ENTRY, SECTOR, read_gpt, tables

PRIORITY = 0xF << 48
TRIES = 0xF << 52
SUCCESS = 1 << 56
TRIAL_PRIORITY = 15
TRIAL_TRIES = 1


def slot_state(attributes):
    return {"priority": (attributes & PRIORITY) >> 48, "tries": (attributes & TRIES) >> 52,
            "successful": bool(attributes & SUCCESS)}


def set_attributes(entries, part, mask, flags):
    offset = (part["index"] - 1) * ENTRY.size + 48
    (current,) = struct.unpack_from("<Q", entries, offset)
    struct.pack_into("<Q", entries, offset, (current & ~mask) | flags)


def vm_partition(parts, slot):
    name = f"pvmfw_{slot}"
    factory = f"factory_{name}"
    require(name in parts or factory in parts, f"Missing partition {name}")
    require(name not in parts or factory not in parts, f"Conflicting {name} and {factory} labels")
    return parts[name] if name in parts else parts[factory]


def hide_vm(entries, parts, slot):
    partition = vm_partition(parts, slot)
    offset = (partition["index"] - 1) * ENTRY.size + 56
    entries[offset:offset + 72] = f"factory_pvmfw_{slot}".encode("utf-16-le").ljust(72, b"\0")


def trial_tables(gpt, parts, slot):
    from factory import inactive
    require(inactive(parts) == slot, "Unsafe trial slot")
    entries = bytearray(gpt.entries)
    hide_vm(entries, parts, slot)
    previous = "b" if slot == "a" else "a"
    mask = PRIORITY | TRIES | SUCCESS
    set_attributes(entries, parts[f"vbmeta_{slot}"], mask, (TRIAL_PRIORITY << 48) | (TRIAL_TRIES << 52))
    set_attributes(entries, parts[f"vbmeta_{previous}"], mask, (14 << 48) | SUCCESS)
    return tables(gpt.header, entries, gpt.primary[:SECTOR])


def confirmation_id(gpt, slot=None):
    """The firmware may clear both priority and tries on the one-shot boot."""
    entries = bytearray(gpt.entries)
    part = next(p for p in gpt.partitions() if p["name"] == "vbmeta_" + (slot or "a"))
    set_attributes(entries, part, TRIES | SUCCESS | (PRIORITY if slot else 0), 0)
    return hashlib.sha256(gpt.header[9] + entries).hexdigest()


def unchanged(fd, reviewed):
    current = read_tables(fd, reviewed.disk_bytes)
    require(current.primary == reviewed.primary and current.secondary == reviewed.secondary,
            "GPT changed since disk review")


def read_tables(fd, size):
    with open(os.dup(fd), "rb") as stream:
        return read_gpt(stream, size)


def read_region(fd, offset, size):
    data = os.pread(fd, size, offset)
    require(len(data) == size, "Short boot region read")
    return data


def write_region(fd, offset, data):
    require(os.pwrite(fd, data, offset) == len(data), "Short boot region write")
    os.fsync(fd)
    require(read_region(fd, offset, len(data)) == data, "Boot region read-back mismatch")


def write_gpt_copy(fd, offset, body, primary, guard=None):
    # The intermediate table has no valid CRC. Compare BOTH copies against
    # their exact expected bytes before every sector, including the header.
    header = SECTOR if primary else len(body) - SECTOR
    start, end = (2 * SECTOR, len(body)) if primary else (0, header)
    for position in (*range(start, end, SECTOR), header):
        sector = body[position:position + SECTOR]
        if read_region(fd, offset + position, SECTOR) != sector:
            if guard:
                guard()
            write_region(fd, offset + position, sector)
            if guard:
                guard.expected[offset][position:position + SECTOR] = sector
    require(read_region(fd, offset, len(body)) == body, "GPT read-back failed")


def publish_tables(fd, original, primary, secondary, *, check=None):
    secondary_offset = original.disk_bytes - len(original.secondary)
    require(len(primary) == len(original.primary) and len(secondary) == len(original.secondary),
            "GPT geometry changed")
    unchanged(fd, original)

    def guard():
        if check:
            check()
        for offset, expected in guard.expected.items():
            require(read_region(fd, offset, len(expected)) == expected, "GPT changed during publication")

    guard.expected = {0: bytearray(original.primary), secondary_offset: bytearray(original.secondary)}
    # Never attempt a compensating write to an unrecognized intermediate disk.
    write_gpt_copy(fd, secondary_offset, secondary, primary=False, guard=guard)
    write_gpt_copy(fd, 0, primary, primary=True, guard=guard)
    result = read_tables(fd, original.disk_bytes)
    require(result.primary == primary and result.secondary == secondary, "GPT copies differ from the plan")
