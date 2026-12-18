#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Confirm the installed slot once logind has an active local Wayland login."""
import json
import os
from pathlib import Path
import stat

from lapis.common import output, require
from lapis.gpt import tables
from slot import SUCCESS, TRIAL_PRIORITY, TRIES, confirmation_id, publish_tables, read_tables, set_attributes, slot_state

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


def main():
    os.umask(0o077)
    expected = json.loads((CONTROL / "trial.json").read_text())
    require(f"enzimos.lapis-slot-a={expected['luks']}" in Path("/proc/cmdline").read_text().split(),
            "The running boot set does not match the slot A trial")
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
        node = os.fstat(fd)
        require(stat.S_ISBLK(node.st_mode) and node.st_rdev == disk.stat().st_rdev and
                output(["blockdev", "--getss", disk]) == "512", "The root disk changed")
        gpt = read_tables(fd, int(output(["blockdev", "--getsize64", disk])))
        require(confirmation_id(gpt) == expected["gpt"], "The installed GPT differs from the slot A trial")
        marker = Path(__file__).with_name("installed-board")
        if marker.exists():
            import factory
            model = marker.read_text().strip()
            require(model in factory.MODELS and output(["/usr/bin/bash", marker.with_name("detect.sh")]) == model,
                    "Installed Googlebook and firmware disagree")
            factory.check_layout(model, gpt, installed=True)
        part = next(part for part in gpt.partitions() if part["name"] == "vbmeta_a")
        require(slot_state(part["attributes"])["priority"] == TRIAL_PRIORITY, "Slot A lost priority")
        entries = bytearray(gpt.entries)
        set_attributes(entries, part, TRIES | SUCCESS, SUCCESS)
        if entries != gpt.entries:
            publish_tables(fd, gpt, *tables(gpt.header, entries, gpt.primary[:512]))
    finally:
        os.close(fd)
    (CONTROL / "confirmed").touch()
    print("Confirmed the installed enzimOS slot A after local desktop login", flush=True)


if __name__ == "__main__":
    main()
