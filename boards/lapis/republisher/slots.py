# SPDX-License-Identifier: MIT
"""Verified publication of a prepared lapis boot set."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from lapis.common import require, sha256
from lapis.gpt import SECTOR, tables
from slot import (hide_vm, unchanged, PRIORITY, SUCCESS, TRIAL_PRIORITY, TRIES, publish_tables,
                  read_region, read_tables, set_attributes, slot_state, write_region)

ROLES = ("boot", "init_boot", "vendor_boot", "vbmeta")
BOOT_FLAGS = PRIORITY | TRIES | SUCCESS
TRIAL = (TRIAL_PRIORITY << 48) | (1 << 52)
CONFIRMED = (TRIAL_PRIORITY << 48) | SUCCESS
FALLBACK = ((TRIAL_PRIORITY - 1) << 48) | SUCCESS
VBMETA = "88434509-d9d1-487d-b82c-15ef964cbd4b"
DATA = "0fc63daf-8483-4772-8e79-3d69d8477de4"


def other(slot):
    return {"a": "b", "b": "a"}[slot]


def layout(gpt):
    parts = {p["name"]: p for p in gpt.partitions()}
    for slot in ("a", "b"):
        for role in ROLES:
            name = f"{role}_{slot}"
            require(name in parts and parts[name]["type_guid"] == (VBMETA if role == "vbmeta" else DATA),
                    f"Missing or incorrect GPT type for {name}")
    return parts


def flags(gpt, active, inactive, active_flags, inactive_flags):
    parts = layout(gpt)
    entries = bytearray(gpt.entries)
    if inactive_flags == TRIAL:
        hide_vm(entries, parts, inactive)
    set_attributes(entries, parts[f"vbmeta_{active}"], BOOT_FLAGS, active_flags)
    set_attributes(entries, parts[f"vbmeta_{inactive}"], BOOT_FLAGS, inactive_flags)
    return tables(gpt.header, entries, gpt.primary[:SECTOR])


def identity(gpt, staged=None):
    parts = layout(gpt)
    entries = bytearray(gpt.entries)
    if staged:
        hide_vm(entries, parts, staged)
    for slot in ("a", "b"):
        set_attributes(entries, parts[f"vbmeta_{slot}"], BOOT_FLAGS, 0)
    return hashlib.sha256(gpt.header[9] + entries).hexdigest()


def validate_images(parts, slot, images):
    require(set(images) == set(ROLES), "Expected all four Android boot images")
    for role, image in images.items():
        path = Path(image)
        require(not path.is_symlink() and path.is_file(), f"Not a regular boot image: {path}")
        require(path.stat().st_size == parts[f"{role}_{slot}"]["size"],
                f"Invalid {role} image length for slot {slot.upper()}")
    from factory import check_header
    for role, path in images.items():
        require(check_header(role, path.read_bytes(), candidate=True), f"Invalid {role} payload")
    return {role: sha256(path) for role, path in images.items()}


def load_fixture(loader, workspace, fd, gpt, active, images):
    """Check both the intended trial and the fallback with the host loader."""
    inactive = other(active)
    parts = layout(gpt)
    with tempfile.TemporaryDirectory(prefix="loader-", dir=workspace) as temp:
        temp = Path(temp)
        fixture = temp / "disk.img"
        with fixture.open("xb") as disk:
            disk.truncate(gpt.disk_bytes)
            for role in ROLES:
                source = parts[f"{role}_{active}"]
                offset = source["start_lba"] * SECTOR
                disk.seek(offset)
                disk.write(read_region(fd, offset, source["size"]))
                disk.seek(parts[f"{role}_{inactive}"]["start_lba"] * SECTOR)
                with images[role].open("rb") as stream:
                    shutil.copyfileobj(stream, disk)
            if "misc" in parts:
                offset = parts["misc"]["start_lba"] * SECTOR
                disk.seek(offset)
                disk.write(read_region(fd, offset, SECTOR))

        log = []
        for selected, tries in ((inactive, TRIAL), (active, 0)):
            primary, secondary = flags(gpt, active, inactive, FALLBACK, tries)
            with fixture.open("r+b") as disk:
                disk.write(primary)
                disk.seek(gpt.disk_bytes - len(secondary))
                disk.write(secondary)
            result = subprocess.run([loader, "-b", "1", fixture], cwd=temp,
                                    text=True, capture_output=True, check=True)
            require("vb2api_load_kernel() returned 0" in result.stdout and
                    parts[f"vbmeta_{selected}"]["partuuid"] in result.stdout,
                    f"Loader refused expected slot {selected.upper()}")
            if tries:
                require("Write(1, 1)" in result.stdout and
                        f"Write({gpt.disk_bytes // SECTOR - 1}, 1)" in result.stdout,
                        "Loader did not request both writes for the one-shot try count")
            log.append(result.stdout + result.stderr)
        return "\n".join(log)


def publish(fd, reviewed, active, images, loader, workspace, receipt, checkpoint):
    """Write only the inactive payload and arm it after the receipt is durable."""
    inactive = other(active)
    unchanged(fd, reviewed)
    gpt = reviewed
    parts = layout(gpt)
    a = slot_state(parts[f"vbmeta_{active}"]["attributes"])
    b = slot_state(parts[f"vbmeta_{inactive}"]["attributes"])
    require(a["successful"] and a["priority"] > 0, "Active slot is not a successful fallback")
    require(a["priority"] > b["priority"] or not b["priority"] or
            not (b["successful"] or b["tries"]), "Another slot can boot before the running slot")
    digests = validate_images(parts, inactive, images)
    log = load_fixture(loader, workspace, fd, gpt, active, images)
    checkpoint("validated")
    require(validate_images(parts, inactive, images) == digests, "Candidate changed after loader check")

    for role in ROLES:
        name = f"{role}_{inactive}"
        data = images[role].read_bytes()
        require(hashlib.sha256(data).hexdigest() == digests[role], f"Staged {role} has changed")
        offset = parts[name]["start_lba"] * SECTOR
        checkpoint("before-" + role)
        unchanged(fd, reviewed)
        write_region(fd, offset, data)
        require(read_region(fd, offset, len(data)) == data, f"Could not verify {name}")
        checkpoint("after-" + role)
    receipt(identity(gpt, inactive), digests, log)
    checkpoint("before-selector")
    publish_tables(fd, gpt, *flags(gpt, active, inactive, FALLBACK, TRIAL))
    checkpoint("armed")


def confirm(fd, disk_bytes, selected, expected_layout, digests):
    """Accept the try state before or after firmware consumes its final try."""
    gpt = read_tables(fd, disk_bytes)
    require(identity(gpt) == expected_layout, "GPT layout changed after publication")
    parts = layout(gpt)
    previous = other(selected)
    require(parts[f"vbmeta_{previous}"]["attributes"] & BOOT_FLAGS == FALLBACK,
            "Previous slot is no longer the successful fallback")
    current = parts[f"vbmeta_{selected}"]["attributes"] & BOOT_FLAGS
    require(current in (0, TRIAL, CONFIRMED), "Unexpected pending slot attributes")
    require(set(digests) == set(ROLES), "Invalid trial image receipt")
    for role, digest in digests.items():
        part = parts[f"{role}_{selected}"]
        data = read_region(fd, part["start_lba"] * SECTOR, part["size"])
        require(hashlib.sha256(data).hexdigest() == digest, f"Running {role} image changed")
    if current != CONFIRMED:
        publish_tables(fd, gpt, *flags(gpt, previous, selected, FALLBACK, CONFIRMED))
