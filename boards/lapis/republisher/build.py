# SPDX-License-Identifier: MIT
"""Build a lapis Android v4 set with the installed AVB identity."""
import os
from pathlib import Path
import stat
import subprocess
import sys

from lapis.common import require
from lapis.cpio import archive

INITRD_BUDGET = 31 * 1024**2
ROLES = ("boot", "init_boot", "vendor_boot", "vbmeta")


def commands(vendor, directory, kernel, initrd, cmdline, key, sizes):
    require(initrd.stat().st_size <= INITRD_BUDGET, "Initramfs exceeds the 31 MiB vendor_boot budget")
    require(len(cmdline.encode()) < 1536 and "\n" not in cmdline, "Invalid lapis kernel options")
    for path in (kernel, initrd, key):
        require(stat.S_ISREG(path.lstat().st_mode), f"Invalid boot input: {path}")
    metadata = key.stat()
    require(metadata.st_uid == 0 and stat.S_IMODE(metadata.st_mode) == 0o600 and metadata.st_nlink == 1,
            "The installed AVB key must be a root-owned private file")
    require(key.parent.stat().st_uid == 0 and not key.parent.stat().st_mode & 0o077,
            "The AVB key directory must be root-only")
    require(all(sizes[role] > 0 and sizes[role] % 4096 == 0 for role in ROLES),
            "Unsupported boot partition sizes")

    mk = [sys.executable, vendor / "mkbootimg/mkbootimg.py", "--header_version", "4"]
    avb = [sys.executable, vendor / "avb/avbtool.py"]
    signing = ["--algorithm", "SHA256_RSA2048", "--key", key]
    images = {role: directory / f"{role}.img" for role in ROLES}
    empty = directory / "empty.cpio"
    empty.write_bytes(archive({}))
    body = initrd.read_bytes()
    padded = directory / "aligned-initramfs.img"
    padded.write_bytes(body + bytes(-len(body) % 4))
    public = directory / "avb-public.pem"

    yield ["openssl", "rsa", "-in", key, "-pubout", "-out", public]
    yield mk + ["--kernel", kernel, "--cmdline", cmdline, "-o", images["boot"]]
    yield mk + ["--ramdisk", empty, "-o", images["init_boot"]]
    yield mk + [
        "--pagesize", "4096", "--vendor_cmdline", cmdline, "--ramdisk_type", "platform",
        "--ramdisk_name", "linux", "--vendor_ramdisk_fragment", padded, "--vendor_boot", images["vendor_boot"],
    ]
    descriptors = []
    for role in ROLES[:-1]:
        yield avb + ["add_hash_footer", "--image", images[role], "--partition_name", role,
                     "--partition_size", str(sizes[role])] + signing
        descriptors.extend(("--include_descriptors_from_image", images[role]))
    yield avb + ["make_vbmeta_image", "--output", images["vbmeta"], "--padding_size", "4096"] + signing + descriptors
    require(images["vbmeta"].stat().st_size <= sizes["vbmeta"], "vbmeta image exceeds factory partition")
    os.truncate(images["vbmeta"], sizes["vbmeta"])
    yield avb + ["verify_image", "--image", images["vbmeta"], "--key", public, "--follow_chain_partitions"]


def build_set(vendor, directory, kernel, initrd, cmdline, key, sizes):
    directory.mkdir(mode=0o700)
    for command in commands(vendor, directory, kernel, initrd, cmdline, key, sizes):
        subprocess.run(command, cwd=directory, stdout=sys.stderr, check=True)
    return {role: directory / f"{role}.img" for role in ROLES}
