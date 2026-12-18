#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Confirm the installed slot once logind has an active local Wayland login."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat

from lapis.common import output, require
from lapis.gpt import tables
import factory
from slot import PRIORITY, read_region, SUCCESS, TRIAL_PRIORITY, TRIES, confirmation_id, publish_tables, read_tables, set_attributes, slot_state

CONTROL = Path("/var/lib/enzimos-control/lapis")
MAPPER = Path("/dev/mapper/enzimos-crypt")


def desktop_ready():
    sessions = output(["loginctl", "list-sessions", "--no-legend", "--no-pager"]).splitlines()
    for row in sessions:
        properties = dict(line.split("=", 1) for line in
                          output(["loginctl", "show-session", row.split()[0], "-p", "Class",
                                  "-p", "Seat", "-p", "Type", "-p", "Active"]).splitlines())
        if properties == {"Class": "user", "Seat": "seat0", "Type": "wayland", "Active": "yes"}:
            return True
    return False


def verify_identity(expected, tokens, runtime):
    markers = [word for word in tokens if word.startswith("enzimos.googlebook=")]
    detected = output(["/usr/bin/bash", runtime / "detect.sh"])
    marker = runtime / "installed-board"
    legacy = "model" not in expected and "slot" not in expected and not markers
    if legacy:
        require(detected == "lapis" and not marker.exists(), "Only verified legacy Lapis is supported")
        model, slot = "lapis", "a"
    else:
        model, slot = expected["model"], expected["slot"]
        require(model in ("lapis", *factory.MODELS) and slot in ("a", "b")
                and markers == [f"enzimos.googlebook={model}"] and marker.read_text().strip() == model
                and detected == model, "Missing or inconsistent installed Googlebook identity")
    boot = [word for word in tokens if word.startswith("enzimos.lapis-slot-")]
    require(boot == [f"enzimos.lapis-slot-{slot}={expected['luks']}"], "Unexpected trial boot set")
    return model, slot, legacy


def main():
    os.umask(0o077)
    expected = json.loads((CONTROL / "trial.json").read_text())
    model, slot, legacy = verify_identity(expected, Path("/proc/cmdline").read_text().split(), Path(__file__).parent)
    if not desktop_ready():
        return

    root_device = Path(output(["findmnt", "-n", "-o", "SOURCE", "--mountpoint", "/"]).split("[", 1)[0])
    require(root_device.resolve() == MAPPER.resolve(), "Root is not the installed LUKS mapper")
    mapper = MAPPER.stat().st_rdev
    slaves = list(Path(f"/sys/dev/block/{os.major(mapper)}:{os.minor(mapper)}/slaves").iterdir())
    userdata = Path("/dev/disk/by-partuuid", expected["userdata"]).resolve(strict=True)
    require([slave.name for slave in slaves] == [userdata.name], "The root backing partition changed")
    disk = Path("/dev", slaves[0].resolve().parent.name)
    fd = os.open(disk, os.O_RDWR | os.O_SYNC | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        node = os.fstat(fd)
        require(stat.S_ISBLK(node.st_mode) and node.st_rdev == disk.stat().st_rdev and
                output(["blockdev", "--getss", disk]) == "512", "The root disk changed")
        gpt = read_tables(fd, int(output(["blockdev", "--getsize64", disk])))
        require(confirmation_id(gpt, None if legacy else slot) == expected["gpt"], "Trial GPT changed")
        parts = {p["name"]: p for p in gpt.partitions()}
        part = parts[f"vbmeta_{slot}"]
        if legacy:
            require(slot_state(part["attributes"])["priority"] == TRIAL_PRIORITY, "Slot A lost priority")
        else:
            factory.check_layout(model, gpt, installed=True)
            for role in factory.ROLES:
                name = f"{role}_{slot}"
                image = parts[name]
                data = read_region(fd, image["start_lba"] * 512, image["size"])
                require(hashlib.sha256(data).hexdigest() == expected["images"][name], "Trial payload changed")
            flags = part["attributes"] & (PRIORITY | TRIES | SUCCESS)
            require(flags in (0, (15 << 48) | (1 << 52), (15 << 48) | SUCCESS), "Unexpected trial state")
        entries = bytearray(gpt.entries)
        set_attributes(entries, part, PRIORITY | TRIES | SUCCESS, (TRIAL_PRIORITY << 48) | SUCCESS)
        if entries != gpt.entries:
            publish_tables(fd, gpt, *tables(gpt.header, entries, gpt.primary[:512]))
    finally:
        os.close(fd)
    (CONTROL / "confirmed").touch()
    print("Confirmed the installed enzimOS slot A after local desktop login", flush=True)


if __name__ == "__main__":
    main()
