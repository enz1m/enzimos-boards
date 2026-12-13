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
TRIAL_TRIES = 3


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


def trial_tables(gpt, parts):
    entries = bytearray(gpt.entries)
    for slot in ("a", "b"):
        partition = vm_partition(parts, slot)
        offset = (partition["index"] - 1) * ENTRY.size + 56
        entries[offset:offset + 72] = f"factory_pvmfw_{slot}".encode("utf-16-le").ljust(72, b"\0")
    set_attributes(entries, parts["vbmeta_a"], PRIORITY | TRIES | SUCCESS,
                   (TRIAL_PRIORITY << 48) | (TRIAL_TRIES << 52))
    b = slot_state(parts["vbmeta_b"]["attributes"])
    set_attributes(entries, parts["vbmeta_b"], PRIORITY, min(b["priority"], 14) << 48)
    return tables(gpt.header, entries, gpt.primary[:SECTOR])


def confirmation_id(gpt):
    """The firmware may consume a try before userspace sees this GPT."""
    entries = bytearray(gpt.entries)
    part = next(p for p in gpt.partitions() if p["name"] == "vbmeta_a")
    set_attributes(entries, part, TRIES | SUCCESS, 0)
    return hashlib.sha256(gpt.header[9] + entries).hexdigest()


def read_tables(fd, size):
    with open(os.dup(fd), "rb") as stream:
        return read_gpt(stream, size)


def read_region(fd, offset, size):
    data = os.pread(fd, size, offset)
    require(len(data) == size, "Short boot region read")
    return data


def write_region(fd, offset, data):
    pending = memoryview(data)
    while pending:
        size = os.pwrite(fd, pending, offset)
        require(size > 0, "Short boot region write")
        pending = pending[size:]
        offset += size
    os.fsync(fd)


def write_gpt_copy(fd, offset, body, primary):
    # Commit the CRC header after its entries. Leave the protective MBR alone.
    header = SECTOR if primary else len(body) - SECTOR
    start, end = (2 * SECTOR, len(body)) if primary else (0, header)
    for position in range(start, end, SECTOR):
        entry_sector = body[position:position + SECTOR]
        if read_region(fd, offset + position, SECTOR) != entry_sector:
            write_region(fd, offset + position, entry_sector)
    write_region(fd, offset + header, body[header:header + SECTOR])
    require(read_region(fd, offset, len(body)) == body, "GPT read-back failed")


def publish_tables(fd, original, primary, secondary):
    secondary_offset = original.disk_bytes - len(secondary)
    require(read_region(fd, 0, len(original.primary)) == original.primary and
            read_region(fd, secondary_offset, len(original.secondary)) == original.secondary,
            "GPT changed before publication")
    try:
        write_gpt_copy(fd, secondary_offset, secondary, primary=False)
        write_gpt_copy(fd, 0, primary, primary=True)
        result = read_tables(fd, original.disk_bytes)
        require(result.primary == primary and result.secondary == secondary, "GPT copies differ from the plan")
    except BaseException:
        # Keep the new boot payload available if the caller cannot verify rollback.
        write_gpt_copy(fd, 0, original.primary, primary=True)
        write_gpt_copy(fd, secondary_offset, original.secondary, primary=False)
        read_tables(fd, original.disk_bytes)
        raise
