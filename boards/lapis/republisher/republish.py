#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Publish a prepared lapis root to the inactive depthcharge slot."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

RUNTIME = Path("/usr/lib/enzimos-lapis")
sys.path[:0] = [str(Path(__file__).parent), str(RUNTIME)]

from lapis.common import output, require, sha256
from build import build_set
from slots import (BOOT_FLAGS, ROLES, TRIAL, confirm, identity, layout, load_fixture, other,
                   publish, read_tables, slot_state, validate_images)

CONTROL = Path("/var/lib/enzimos-control/lapis")
AVB_KEY = CONTROL / "slot-a/avb-private.pem"
MAPPER = Path("/dev/mapper/enzimos-crypt")
RELEASE = re.compile(r"[A-Za-z0-9._+-]{1,128}")
GENERATION = re.compile(r"enzimos-(?:lapis|old-api)-([a-f0-9]{32})")
BOOT_MARKER = "enzimos.lapis-slot="
PENDING = CONTROL / "update-pending.json"
PHASE = CONTROL / "update-phase"
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


def atomic(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content.encode())
            stream.flush()
            os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def mount_value(path, field):
    return output(["findmnt", "-n", "-o", field, "--mountpoint", path])


def read_json(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 8192,
            f"Missing or invalid lapis state: {path.name}")
    return json.loads(path.read_text())


def running_slot():
    tokens = Path("/proc/cmdline").read_text().split()
    markers = [word.removeprefix(BOOT_MARKER) for word in tokens if word.startswith(BOOT_MARKER)]
    if not markers:
        slots = [slot for slot in "ab" for word in tokens if word.startswith(f"enzimos.lapis-slot-{slot}=")]
        require(len(slots) == 1, "Unknown Googlebook boot set")
        return slots[0], None
    require(len(markers) == 1 and re.fullmatch(r"[ab]:[a-f0-9]{32}", markers[0]), "Invalid lapis slot marker")
    return tuple(markers[0].split(":"))


def running_disk():
    marker = RUNTIME / "installed-board"
    markers = [t for t in Path("/proc/cmdline").read_text().split() if t.startswith("enzimos.googlebook=")]
    detected = output(["/usr/bin/bash", RUNTIME / "detect.sh"])
    if marker.exists():
        model = marker.read_text().strip()
        require(model in ("lapis", "moonstone", "ruby") and markers == [f"enzimos.googlebook={model}"]
                and detected == model, "Installed Googlebook and firmware disagree")
    else:
        require(not markers and detected == "lapis", "Only verified legacy Lapis can omit a marker")
    require(mount_value("/", "FSTYPE") == "btrfs" and
            Path(mount_value("/", "SOURCE").split("[", 1)[0]).resolve() == MAPPER.resolve(strict=True),
            "Running root does not match the lapis LUKS mapper")
    control_mount = CONTROL.parent
    require(Path(mount_value(control_mount, "SOURCE").split("[", 1)[0]).resolve() == MAPPER.resolve() and
            mount_value(control_mount, "FSROOT") == "/enzimos-control" and
            CONTROL.stat().st_uid == 0 and not CONTROL.stat().st_mode & 0o077,
            "State must be in the private control subvolume")
    node = MAPPER.stat().st_rdev
    children = list(Path(f"/sys/dev/block/{os.major(node)}:{os.minor(node)}/slaves").iterdir())
    require(len(children) == 1, "Expected one LUKS backing partition")
    disk = Path("/dev", children[0].resolve().parent.name)
    require(not disk.is_symlink(), "Unexpected disk symlink")
    if (RUNTIME / "whole_disk.py").is_file():
        import whole_disk
        whole_disk.internal(Path("/sys/class/block") / disk.name)
    else:
        require(re.fullmatch(r"nvme[0-9]+n[0-9]+", disk.name) and
                output(["lsblk", "-dnro", "RO,RM,LOG-SEC", disk]).split() == ["0", "0", "512"],
                "Expected a writable internal 512-byte-sector NVMe")
    return disk, children[0].name


@contextmanager
def locked_disk(*, readonly=False):
    disk, userdata = running_disk()
    with (CONTROL / "republish.lock").open("a") as lock:
        fcntl.flock(lock, (fcntl.LOCK_SH if readonly else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        mode = os.O_RDONLY if readonly else os.O_RDWR | os.O_SYNC
        fd = os.open(disk, mode | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, (fcntl.LOCK_SH if readonly else fcntl.LOCK_EX) | fcntl.LOCK_NB)
            info = os.fstat(fd)
            size = int(output(["blockdev", "--getsize64", disk]))
            require(stat.S_ISBLK(info.st_mode) and info.st_rdev == disk.stat().st_rdev, "NVMe identity changed")
            gpt = read_tables(fd, size)
            marker = RUNTIME / "installed-board"
            if marker.exists():
                import factory
                factory.check_layout(marker.read_text().strip(), gpt, installed=True)
            sep = "p" if disk.name[-1].isdigit() else ""
            require(f"{disk.name}{sep}{layout(gpt)['userdata']['index']}" == userdata, "LUKS mapper is not GPT userdata")
            yield fd, size, gpt
        finally:
            os.close(fd)


def check_root(root, generation_name):
    require(mount_value(root, "FSROOT") == "/" + generation_name and mount_value(root, "FSTYPE") == "btrfs" and
            Path(mount_value(root, "SOURCE").split("[", 1)[0]).resolve() == MAPPER.resolve(),
            "Stage must be a separate mounted subvolume on the installed LUKS mapper")
    require(mount_value("/", "FSROOT") != "/" + generation_name, "Refusing to update the running root")
    return output(["btrfs", "inspect-internal", "rootid", root])


def candidate_options(root_name, slot, generation):
    options = [
        word for word in Path("/etc/kernel/cmdline").read_text().split()
        if not word.startswith(("enzimos.lapis-slot", "rootflags=", "BOOT_IMAGE=", "initrd=", "panic=", "mem_sleep_default="))
    ]
    require([word for word in options if word.startswith("root=")] == [f"root={MAPPER}"],
            "Installed kernel options do not identify the lapis root mapper")
    options.extend((f"rootflags=subvol={root_name}", f"{BOOT_MARKER}{slot}:{generation}", "mem_sleep_default=s2idle", "panic=20"))
    return " ".join(options)


def publish_generation(root, generation_name, staged, *, self_test=False):
    match = GENERATION.fullmatch(generation_name)
    require(match is not None, "Invalid lapis generation name")
    generation = match.group(1)
    root_id = check_root(root, generation_name)
    data = read_json(staged / "boot.json")
    release = data["kernel_release"]
    require(RELEASE.fullmatch(release), "Invalid staged kernel release")
    kernel = root / "usr/lib/modules" / release / "vmlinuz"
    initrd = staged / "initramfs.img"
    require(sha256(kernel) == data["kernel_sha256"] and sha256(initrd) == data["initramfs_sha256"],
            "Staged kernel or initramfs changed after the transaction")
    require((kernel.parent / "modules.dep.bin").is_file(), "Staged kernel has no module dependencies")
    require(read_json(root / "etc/enzimos/storage.json")["root_subvol"] == generation_name,
            "Staged storage configuration is not bound to the generation")
    require(any(line.split()[:3][1:] == ["/", "btrfs"] and
                f"subvol={generation_name}" in line.split()[3].split(",")
                for line in (root / "etc/fstab").read_text().splitlines() if len(line.split()) >= 4),
            "Staged fstab root does not match the generation")

    active, previous_generation = running_slot()
    require(previous_generation is not None or (CONTROL / "confirmed").is_file(),
            "Confirm the original install before publishing updates")
    inactive = other(active)
    options = candidate_options(generation_name, inactive, generation)
    reason = "kernel" if release != os.uname().release else "boot-files"
    with locked_disk(readonly=self_test) as (fd, size, gpt), tempfile.TemporaryDirectory(
        prefix="publish-", dir=CONTROL
    ) as work:
        work = Path(work)
        parts = layout(gpt)
        sizes = {role: parts[f"{role}_{inactive}"]["size"] for role in ROLES}
        if not self_test:
            atomic(PHASE, "staging\n")
        images = build_set(RUNTIME / "vendor", work / "boot-set", kernel, initrd,
                           options, AVB_KEY, sizes)
        require(root_id == check_root(root, generation_name), "Staged root identity changed")
        if self_test:
            validate_images(parts, inactive, images)
            log = load_fixture(RUNTIME / "load_android_test", work, fd, gpt, active, images)
            atomic(CONTROL / "update-self-test.log", log)
            print(json.dumps({"status": "qualified-boot-set", "generation": generation,
                              "layout": identity(gpt), "reboot_requested": False}))
            return
        subprocess.run(["btrfs", "filesystem", "sync", root], stdout=sys.stderr, check=True)

        def receipt(disk_layout, digests, log):
            atomic(CONTROL / "update-loader.log", log)
            atomic(PENDING, json.dumps({
                "generation": generation, "root": generation_name, "root_id": root_id,
                "slot": inactive, "kernel_release": release, "layout": disk_layout,
                "images": digests, "boot_id": BOOT_ID.read_text().strip(), "reason": reason,
            }) + "\n")

        publish(fd, gpt, active, images, RUNTIME / "load_android_test", work, receipt,
                lambda phase: atomic(PHASE, phase + "\n"))
    print(json.dumps({"generation": generation, "status": "prepared-not-rebooted", "reboot_requested": False,
                      "activation": {"action": "restart", "reasons": [reason]}}))


def status():
    activation = None
    generation = None
    if PENDING.is_file():
        with locked_disk(readonly=True) as (_, _, gpt):
            pending = read_json(PENDING)
            if pending["boot_id"] == BOOT_ID.read_text().strip() and pending["layout"] == identity(gpt):
                if layout(gpt)[f"vbmeta_{pending['slot']}"]["attributes"] & BOOT_FLAGS == TRIAL:
                    activation = {"action": "restart", "reasons": [pending["reason"]]}
                    generation = pending["generation"]
    print(json.dumps({"activation": activation, "generation": generation}))


def preflight():
    active, generation = running_slot()
    with locked_disk(readonly=True) as (_, _, gpt):
        parts = layout(gpt)
        current = slot_state(parts[f"vbmeta_{active}"]["attributes"])
        inactive = slot_state(parts[f"vbmeta_{other(active)}"]["attributes"])
        require(current["successful"] and current["priority"] > 0 and
                (generation is not None or (CONTROL / "confirmed").is_file()), "Confirm the running slot first")
        require(current["priority"] > inactive["priority"] or not inactive["priority"] or
                not (inactive["successful"] or inactive["tries"]), "A lapis trial is already awaiting restart")
        print(json.dumps({"status": "ready"}))


def keep_update_log():
    """Move the update's Pacman log, written below the shared log folder, into that folder."""
    if not os.path.ismount("/var/log"):
        return
    view = Path(tempfile.mkdtemp(dir="/run"))
    try:
        output(["mount", "--bind", "/", view])
        try:
            written = view / "var/log/pacman.log"
            if written.is_file():
                with open("/var/log/pacman.log", "ab") as shared:
                    shared.write(written.read_bytes())
                written.unlink()
        finally:
            output(["umount", view])
    finally:
        view.rmdir()


def confirm_generation():
    """Return whether this boot has nothing left to confirm."""
    if not PENDING.exists() or (PHASE.is_file() and PHASE.read_text().strip() == "confirmed"):
        return True
    selected, generation = running_slot()
    pending = read_json(PENDING)
    if pending.get("diagnostic") or generation != pending["generation"] or selected != pending["slot"]:
        return True
    require(mount_value("/", "FSROOT") == "/" + pending["root"] and
            output(["btrfs", "inspect-internal", "rootid", "/"]) == pending["root_id"] and
            os.uname().release == pending["kernel_release"], "Running root or kernel differs from the trial")
    from importlib import import_module

    if not import_module("confirm-slot").desktop_ready():
        return False
    with locked_disk() as (fd, size, _):
        require(read_json(PENDING) == pending, "Pending trial changed during confirmation")
        confirm(fd, size, selected, pending["layout"], pending["images"])
        atomic(PHASE, "confirmed\n")
    try:
        keep_update_log()
    except (OSError, subprocess.SubprocessError) as error:
        print(f"The update's Pacman log stays in the system copy: {error}", file=sys.stderr)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for operation in ("publish", "self-test"):
        publication = commands.add_parser(operation)
        publication.add_argument("root", type=Path)
        publication.add_argument("generation")
        publication.add_argument("staged", type=Path)
    commands.add_parser("confirm")
    commands.add_parser("status")
    commands.add_parser("preflight")
    args = parser.parse_args()
    require(os.geteuid() == 0, "Lapis boot publication requires root")
    os.umask(0o077)
    if args.command == "confirm":
        if confirm_generation():
            # A new update needs a restart, which starts the timer again.
            subprocess.run(["systemctl", "stop", "--no-block", "enzimos-lapis-confirm-update.timer"], check=True)
    elif args.command == "status":
        status()
    elif args.command == "preflight":
        preflight()
    else:
        publish_generation(args.root.resolve(strict=True), args.generation, args.staged.resolve(strict=True),
                           self_test=args.command == "self-test")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, KeyError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"lapis republisher: {error}")
