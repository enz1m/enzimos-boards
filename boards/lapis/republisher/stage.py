#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Pacman hook for a detached root with a supervisor-owned work mount."""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

WORK = Path("/run/enzimos-lapis-stage")
TOOLS = Path("/usr/lib/enzimos-lapis")
sys.path.insert(0, str(TOOLS))

from lapis.common import require, sha256
from lapis.cpio import archive

BUDGET = 31 * 1024**2
RELEASE = re.compile(r"[A-Za-z0-9._+-]{1,128}")
ROOT = re.compile(r"enzimos-(?:lapis|old-api)-[a-f0-9]{32}")


def assert_staged_root():
    info = WORK.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o077,
            "Missing private lapis transaction work mount")
    request_path = WORK / "request.json"
    info = request_path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o077 and info.st_size < 4096,
            "Invalid lapis transaction request")
    request = json.loads(request_path.read_text())
    root = request["root"]
    require(ROOT.fullmatch(root), "Invalid staged root name")
    require(request["root_device"] == os.stat("/").st_dev and
            request["root_device"] != request["live_device"], "This hook needs a detached staged root")
    require(json.loads(Path("/etc/enzimos/storage.json").read_text())["root_subvol"] == root,
            "Storage configuration does not identify the staged root")
    require(f"rootflags=subvol={root}" not in Path("/proc/cmdline").read_text().split(),
            "Use the enzimOS staged update path for lapis boot inputs")


def microcode():
    fields = dict(tuple(part.strip() for part in row.split(":", 1))
                  for row in Path("/proc/cpuinfo").read_text().split("\n\n", 1)[0].splitlines()
                  if ":" in row)
    if fields.get("vendor_id") != "GenuineIntel":
        return b""
    name = "-".join(f"{int(fields[key]):02x}" for key in ("cpu family", "model", "stepping"))
    path = Path("/usr/lib/firmware/intel-ucode") / name
    if not path.is_file():
        return b""
    return archive({"kernel": (0o40755, b""), "kernel/x86": (0o40755, b""),
                    "kernel/x86/microcode": (0o40755, b""),
                    "kernel/x86/microcode/GenuineIntel.bin": (0o100644, path.read_bytes())})


def stage():
    owned = subprocess.check_output(["pacman", "-Qlq", "linux"], text=True).splitlines()
    kernels = [Path(path).parent for path in owned
               if re.fullmatch(r"/usr/lib/modules/[A-Za-z0-9._+-]{1,128}/vmlinuz", path)]
    require(len(kernels) == 1, "The staged transaction must keep exactly one Arch linux kernel")
    modules, = kernels
    release = modules.name
    require(RELEASE.fullmatch(release), "Invalid kernel release")
    kernel = modules / "vmlinuz"
    require(kernel.is_file() and not kernel.is_symlink(), "Missing staged kernel")
    subprocess.run(["depmod", "-a", release], check=True)
    require((modules / "modules.dep.bin").is_file(), "Missing staged module dependencies")
    with tempfile.TemporaryDirectory(prefix="initramfs-", dir=WORK) as work:
        work = Path(work)
        compressed = work / "compressed.img"
        subprocess.run(["mkinitcpio", "-k", release, "-c", TOOLS / "mkinitcpio.conf", "-g", compressed],
                       check=True)
        early = microcode()
        require(len(early) + compressed.stat().st_size <= BUDGET, "Initramfs exceeds the vendor_boot budget")
        initrd = work / "initramfs.img"
        with initrd.open("xb") as stream, compressed.open("rb") as source:
            stream.write(early)
            shutil.copyfileobj(source, stream)
            stream.flush()
            os.fsync(stream.fileno())
        receipt = work / "boot.json"
        receipt.write_text(json.dumps({
            "kernel_release": release,
            "kernel_sha256": sha256(kernel),
            "initramfs_sha256": sha256(initrd),
        }) + "\n")
        with receipt.open("rb") as stream:
            os.fsync(stream.fileno())
        initrd.replace(WORK / initrd.name)
        receipt.replace(WORK / receipt.name)
        fd = os.open(WORK, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def main():
    require(os.geteuid() == 0 and sys.argv[1:] in (["pre"], ["post"]), "Invalid staging mode")
    os.umask(0o077)
    assert_staged_root()
    if sys.argv[1] == "post":
        stage()
    else:
        # A failed post hook must not leave an earlier transaction's receipt usable.
        for name in ("boot.json", "initramfs.img"):
            (WORK / name).unlink(missing_ok=True)
        fd = os.open(WORK, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, KeyError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"lapis boot staging: {error}")
