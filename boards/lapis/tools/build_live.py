#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Wrap a pinned enzimOS ISO in a lapis Android v4 live disk."""
import argparse
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
KIT_HEAD = "6171ccbefdb3de800a04c323b52758677ba041c1"
ISO_HASH = "d7d597b907ef07ef2238152c943a8014e93502e83331e51a3f39346857b5c80d"
KERNEL_HASH = "bd29bdc2a71924ae76a60fc7fc5eb1794fb224e6dd8c70bc0b0811c351a79f7c"
CMDLINE = (
    "rd.systemd.gpt_auto=no systemd.gpt_auto=no "
    "rd.systemd.wants=enzimos-live-root.service systemd.firstboot=no "
    "modprobe.blacklist=xe,snd_sof_pci_intel_ptl snd_intel_dspcfg.dsp_driver=3 "
    "snd_intel_sdw_acpi.sdw_link_mask=0xF mem_sleep_default=s2idle "
    "console=tty0 systemd.log_color=no panic=30"
)
MIB = 1024**2
VBMETA = "88434509-d9d1-487d-b82c-15ef964cbd4b"
LINUX_DATA = "0fc63daf-8483-4772-8e79-3d69d8477de4"
BASIC_DATA = "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"
UPDATE_SOURCE = ROOT / "installer/root/usr/lib/enzimos-lapis"
sys.path.insert(0, str(UPDATE_SOURCE))
import update_runtime


def stage_initrd(stock, output, archive, installer_ui, kit, updates=None):
    files = {}

    def add(source, destination, mode=0o100644):
        for parent in reversed(Path(destination).parents):
            if parent != Path("."):
                files.setdefault(parent.as_posix(), (0o40755, b""))
        files[destination] = (mode, source.read_bytes())

    add(ROOT / "live/20-lapis-layer.conf",
        "etc/systemd/system/enzimos-live-root.service.d/20-lapis-layer.conf")
    add(ROOT / "live/stage.sh", "usr/lib/enzimos-lapis/stage.sh")
    sleep = "etc/systemd/sleep.conf.d/90-enzimos-lapis.conf"
    add(ROOT / "installer/target" / sleep, "usr/lib/enzimos-lapis/root/" + sleep)
    for directory in ("root", "board"):
        tree = ROOT / "live" / directory
        for path in sorted(tree.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                add(path, f"usr/lib/enzimos-lapis/{path.relative_to(ROOT / 'live')}")
    if installer_ui:
        add_installer(files, add, installer_ui, kit, output.parent, updates)

    with stock.open("rb") as source, output.open("xb") as dest:
        shutil.copyfileobj(source, dest)
        dest.write(bytes(-dest.tell() % 4))
        dest.write(archive(files))


def add_installer(files, add, installer_ui, kit, work, updates):
    prefix = "usr/lib/enzimos-lapis"
    overlay = f"{prefix}/installer"
    runtime = f"{overlay}/{prefix}"
    add(ROOT / "live/stage.sh", f"{prefix}/preview-stage.sh")
    add(ROOT / "installer/stage.sh", f"{prefix}/stage.sh")
    packed = work / "installer-ui.zst"
    subprocess.run(["zstd", "-T2", "-10", "-o", packed, "--", installer_ui], check=True)
    add(packed, f"{runtime}/installer-ui.zst")
    for tree, dest in (
        (ROOT / "installer/root", overlay),
        (ROOT / "live/board", f"{runtime}/target"),
        (ROOT / "installer/target", f"{runtime}/target"),
    ):
        for path in sorted(tree.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                name = path.relative_to(tree)
                mode = 0o100755 if path.name == "ui-install.sh" else 0o100644
                add(path, f"{dest}/{name}", mode)
    for name in ("__init__.py", "gpt.py", "common.py", "cpio.py", "boot.py"):
        add(kit / "lapis" / name, f"{runtime}/lapis/{name}")
    for name in ("mkbootimg/mkbootimg.py", "mkbootimg/gki/generate_gki_certificate.py", "avb/avbtool.py"):
        add(kit / "vendor" / name, f"{runtime}/vendor/{name}")
    add(kit / "build/load_android_test", f"{runtime}/load_android_test", 0o100755)
    add(ROOT.parents[1] / "LICENSE", f"{runtime}/licenses/enzimos-googlebook.txt")
    add(ROOT.parents[1] / "LICENSE.lapis-toolkit", f"{runtime}/licenses/lapis-adaptations.txt")
    add(kit / "LICENSE", f"{runtime}/licenses/lapis-toolkit.txt")
    add(kit / "tools/LICENSE.chromium", f"{runtime}/licenses/vboot.txt")
    add(kit / "vendor/avb/LICENSE", f"{runtime}/licenses/avb.txt")
    add(ROOT.parents[1] / "LICENSES/Apache-2.0.txt", f"{runtime}/licenses/mkbootimg.txt")
    service = f"{runtime}/target/etc/systemd/system/enzimos-lapis-graphics.service"
    mode, body = files[service]
    condition = b"ExecCondition=/usr/bin/grep -qx 0xb090 /sys/bus/pci/devices/0000:00:02.0/device\n"
    files[service] = (mode, body.replace(b"ExecStart=", condition + b"ExecStart=", 1))
    if updates:
        stage_update_runtime(add, updates, work, f"{runtime}/update-runtime")


def stage_update_runtime(add, updates, work, destination):
    source, digests = updates
    bundle = work / "update-runtime"
    bundle.mkdir()
    for name in update_runtime.BINARIES:
        packed = bundle / (name + ".zst")
        subprocess.run(["zstd", "-T2", "-10", "-o", packed, "--", source / name], check=True)
        add(packed, f"{destination}/{packed.name}")
    from lapis.common import save_json
    receipt = bundle / "sha256.json"
    save_json(receipt, digests, 0o644)
    add(receipt, f"{destination}/{receipt.name}")
    publisher = ROOT / "republisher"
    for subdir, paths in (("", update_runtime.PUBLISHER), ("hooks", update_runtime.HOOKS),
                          ("systemd", update_runtime.UNITS)):
        for name in paths:
            add(publisher / subdir / name, f"{destination}/{name}")
    for name in update_runtime.ADMISSION:
        add(ROOT / "migration" / name, f"{destination}/{name}")


def build_boot_set(kernel, initrd, work, vendor, key, archive, run):
    # The external-drive baseline places the large ramdisk in init_boot.
    mkbootimg = [sys.executable, vendor / "mkbootimg/mkbootimg.py", "--header_version", "4"]
    avb = [sys.executable, vendor / "avb/avbtool.py"]
    signing = ["--algorithm", "SHA256_RSA2048", "--key", key]
    empty = work / "empty.cpio"
    empty.write_bytes(archive({}))
    boot, init_boot, vendor_boot, vbmeta = (
        work / f"{name}_a.img" for name in ("boot", "init_boot", "vendor_boot", "vbmeta")
    )
    run([*mkbootimg, "--kernel", kernel, "--cmdline", CMDLINE, "-o", boot])
    run([*mkbootimg, "--ramdisk", initrd, "-o", init_boot])
    run([*mkbootimg, "--pagesize", "4096", "--vendor_cmdline", CMDLINE,
         "--ramdisk_type", "platform", "--ramdisk_name", "empty",
         "--vendor_ramdisk_fragment", empty, "--vendor_boot", vendor_boot])
    descriptors = []
    for path in (boot, init_boot, vendor_boot):
        size = ((path.stat().st_size + MIB - 1) // MIB + 1) * MIB
        name = path.stem.removesuffix("_a")
        run([*avb, "add_hash_footer", "--image", path, "--partition_name", name,
             "--partition_size", str(size), *signing])
        (work / f"{name}.img").symlink_to(path.name)
        descriptors.extend(["--include_descriptors_from_image", path])
    run([*avb, "make_vbmeta_image", "--output", vbmeta, "--padding_size", "4096",
         *signing, *descriptors])
    with vbmeta.open("r+b") as output:
        output.truncate(MIB)
    public = work / "avb-public.pem"
    run(["openssl", "rsa", "-in", key, "-pubout", "-out", public])
    run([*avb, "verify_image", "--image", vbmeta, "--key", public])
    misc = work / "misc.img"
    with misc.open("xb") as output:
        output.truncate(MIB)
    return boot, init_boot, vendor_boot, vbmeta, misc


def write_disk(image, iso, boot_set, gpt):
    entries = bytearray(128 * 128)
    cursor = MIB
    parts = [(iso, "ISO9660", BASIC_DATA, 0)]
    for path in boot_set:
        if path.stem == "vbmeta_a":
            parts.append((path, path.stem, VBMETA, (15 << 48) | (1 << 56)))
        else:
            parts.append((path, path.stem, LINUX_DATA, 0))

    with image.open("xb") as out:
        for index, (source, name, kind, attributes) in enumerate(parts):
            size = source.stat().st_size
            if size == 0 or size % gpt.SECTOR:
                raise RuntimeError(f"Unaligned partition payload: {source}")
            first = cursor // gpt.SECTOR
            last = first + size // gpt.SECTOR - 1
            gpt.ENTRY.pack_into(entries, index * gpt.ENTRY.size, uuid.UUID(kind).bytes_le,
                                uuid.uuid4().bytes_le, first, last, attributes,
                                name.encode("utf-16-le"))
            out.seek(cursor)
            with source.open("rb") as data:
                shutil.copyfileobj(data, out, length=8 * MIB)
            cursor = (out.tell() + MIB - 1) // MIB * MIB

        backup_lba = cursor // gpt.SECTOR + 32
        mbr = bytearray(gpt.SECTOR)
        mbr[450] = 0xee
        struct.pack_into("<II", mbr, 454, 1, min(backup_lba, 0xffffffff))
        mbr[510:512] = b"\x55\xaa"
        header = [b"EFI PART", 0x10000, 92, 0, 0, 1, backup_lba, 34,
                  cursor // gpt.SECTOR - 1, uuid.uuid4().bytes_le, 2, 128, 128, 0]
        primary, secondary = gpt.tables(header, entries, mbr)
        out.seek(0)
        out.write(primary)
        out.seek(cursor)
        out.write(secondary)

    with image.open("rb") as disk:
        return gpt.read_gpt(disk, image.stat().st_size).partitions()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iso", required=True, type=Path)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--key", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--installer-ui", type=Path, help="Patched lapis installer executable")
    parser.add_argument("--lapis-update-runtime", type=Path,
                        help="Directory holding the five board update executables")
    args = parser.parse_args()
    kit = args.kit.resolve()
    revision = subprocess.check_output(["git", "-C", kit, "rev-parse", "HEAD"], text=True).strip()
    if revision != KIT_HEAD:
        raise RuntimeError(f"Expected lapis toolkit revision {KIT_HEAD}")
    sys.path.insert(0, str(kit))
    from lapis import gpt
    from lapis.common import new_regular_output, require, require_regular, run, save_json, sha256
    from lapis.cpio import archive

    iso = args.iso.resolve()
    require_regular(iso)
    require(sha256(iso) == ISO_HASH, "Unexpected ISO digest")
    key = args.key.absolute()
    require_regular(key)
    require(key.stat().st_mode & 0o077 == 0, "Use a private development key with mode 0600")

    output = new_regular_output(args.output).absolute()
    manifest = new_regular_output(output.with_suffix(".manifest.json"))
    checksum = new_regular_output(output.parent / "SHA256SUMS")
    work = output.with_suffix(".build")
    work.mkdir(mode=0o700)
    kernel = work / "vmlinuz-linux"
    stock = work / "stock-initramfs.img"
    initrd = work / "live-initramfs.img"
    run(["xorriso", "-osirrox", "on", "-indev", iso,
         "-extract", "/boot/vmlinuz-linux", kernel,
         "-extract", "/boot/enzimos-live.img", stock])
    require(sha256(kernel) == KERNEL_HASH, "Unexpected kernel in ISO")
    installer_ui = args.installer_ui.resolve() if args.installer_ui else None
    if installer_ui:
        require_regular(installer_ui)
        require_regular(kit / "build/load_android_test")
    update_bundle = None
    if args.lapis_update_runtime:
        require(installer_ui is not None, "A lapis update runtime requires the installer")
        source = args.lapis_update_runtime.resolve(strict=True)
        for name in update_runtime.BINARIES:
            require_regular(source / name)
        update_bundle = (source, {name: sha256(source / name) for name in update_runtime.BINARIES})
    stage_initrd(stock, initrd, archive, installer_ui, kit, update_bundle)
    boot_set = build_boot_set(kernel, initrd, work, kit / "vendor", key, archive, run)
    parts = write_disk(output, iso, boot_set, gpt)
    digest = sha256(output)
    information = dict(
        image=output.name, sha256=digest, size=output.stat().st_size,
        iso_sha256=ISO_HASH, kernel_sha256=KERNEL_HASH,
        initramfs_sha256=sha256(initrd), cmdline=CMDLINE,
        partitions=parts, installer=bool(installer_ui), debug_ssh=False,
    )
    if update_bundle:
        information["lapis_update_runtime_sha256"] = update_bundle[1]
    save_json(manifest, information, 0o644)
    with checksum.open("x") as sums:
        sums.write(f"{digest}  {output.name}\n")
    print(f"{output}\nSHA-256 {digest}")


if __name__ == "__main__":
    main()
