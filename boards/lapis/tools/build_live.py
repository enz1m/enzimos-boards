#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Wrap a pinned enzimOS ISO in a lapis Android v4 live disk."""
import argparse
import json
from verify_disk import verify_disk
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import uuid
import live_ramdisk
import googlebook

ROOT = Path(__file__).resolve().parents[1]
KIT_HEAD = "6171ccbefdb3de800a04c323b52758677ba041c1"
ISO_HASH = "d2743b1fd97c1b4fcdb7d870a8d9b44df01694d442dbe8c182b6964bcc123794"
BASE_RECEIPT_HASH = "328265ecc610d7f402720438dfcdd3e434b1c0d05c962750f779e7da7168e206"
KERNEL_HASH = "382aa510d8a2ee34e8645653db8ead5ea6b640a5775473e9a7ad7be10b7d3e56"
CMDLINE = (
    "rd.systemd.gpt_auto=no systemd.gpt_auto=no "
    "rd.systemd.wants=enzimos-live-root.service systemd.firstboot=no "
    "modprobe.blacklist=xe,snd_sof_pci_intel_ptl snd_intel_dspcfg.dsp_driver=3 "
    "snd_intel_sdw_acpi.sdw_link_mask=0xF mem_sleep_default=s2idle "
    "console=tty0 systemd.log_color=no panic=30 quiet splash plymouth.ignore-serial-consoles "
    "loglevel=2 rd.systemd.show_status=error systemd.show_status=error "
    "vt.global_cursor_default=0 fbcon=vc:2-62,nodefer"
)
MIB = 1024**2
VBMETA = "88434509-d9d1-487d-b82c-15ef964cbd4b"
LINUX_DATA = "0fc63daf-8483-4772-8e79-3d69d8477de4"
BASIC_DATA = "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"
UPDATE_SOURCE = ROOT / "installer/root/usr/lib/enzimos-lapis"
sys.path.insert(0, str(UPDATE_SOURCE))
import update_runtime
sys.path.insert(0, str(ROOT / "migration"))
import package_gate


def stage_initrd(stock, output, archive, installer_ui, kit, updates=None, fingerprint_drivers=()):
    files = {}

    def add(source, destination, mode=0o100644):
        for parent in reversed(Path(destination).parents):
            if parent != Path("."):
                files.setdefault(parent.as_posix(), (0o40755, b""))
        files[destination] = (mode, source.read_bytes())

    emergency = "etc/systemd/system/emergency.service.d/50-boot-console.conf"
    add(ROOT / "installer/target" / emergency, emergency)
    add(ROOT / "installer/target" / emergency, "usr/lib/enzimos-lapis/root/" + emergency)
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
    googlebook.add_overlays(add, files)
    packed = {}
    if installer_ui:
        add_installer(files, add, installer_ui, kit, output.parent, updates)
        for path in fingerprint_drivers:
            add(path, f"usr/lib/enzimos-lapis/installer/usr/lib/enzimos-lapis/fingerprint-drivers/{path.name}")
        packed = live_ramdisk.split_payload(files, archive, output.parent / "payload.cpio")
    else:
        add(ROOT / "live/require-preview.conf",
            "etc/systemd/system/initrd-switch-root.service.d/50-require-preview.conf")
    with stock.open("rb") as source, output.open("xb") as dest:
        shutil.copyfileobj(source, dest)
        dest.write(bytes(-dest.tell() % 4))
        dest.write(archive(files))
    return files, packed


def add_installer(files, add, installer_ui, kit, work, updates):
    prefix = "usr/lib/enzimos-lapis"
    overlay = f"{prefix}/installer"
    runtime = f"{overlay}/{prefix}"
    add(googlebook.SHARED / "detect.sh", f"{runtime}/detect.sh")
    googlebook.add_targets(add, files, runtime)
    add(ROOT / "installer/require-staging.conf",
        "etc/systemd/system/initrd-switch-root.service.d/50-require-staging.conf")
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
    add(ROOT.parents[1] / "LICENSE", f"{runtime}/licenses/enzimos-lapis.txt")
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
    source, digests, delta = updates
    bundle = work / "update-runtime"
    bundle.mkdir()
    for name, entry in sorted(delta["packages"].items()):
        filename = f"{name}-{entry['version']}-{package_gate.PACKAGES[name]}.pkg.tar.zst"
        for item in (filename, filename + ".sig"):
            add(source / "packages" / item, f"{destination}/packages/{item}")
    from lapis.common import save_json
    receipt = bundle / "sha256.json"
    save_json(receipt, digests, 0o644)
    add(receipt, f"{destination}/{receipt.name}")
    receipt = bundle / "delta.json"
    save_json(receipt, delta, 0o644)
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


def write_disk(image, iso, boot_set, gpt, payload):
    entries = bytearray(128 * 128)
    cursor = MIB
    parts = [(iso, "ISO9660", BASIC_DATA, 0)]
    for path in boot_set:
        if path.stem == "vbmeta_a":
            parts.append((path, path.stem, VBMETA, (15 << 48) | (1 << 56)))
        else:
            parts.append((path, path.stem, LINUX_DATA, 0))

    if payload:
        parts.append((payload, "ENZIMOS_PAYLOAD", LINUX_DATA, 0))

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
        table = gpt.read_gpt(disk, image.stat().st_size)
        if table.primary != primary or table.secondary != secondary:
            raise ValueError("Final GPT differs from requested disk layout")
        return table.partitions()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iso", required=True, type=Path)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--key", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--installer-ui", type=Path, help="Patched lapis installer executable")
    parser.add_argument("--lapis-update-runtime", type=Path,
                        help="Directory holding the signed board repository")
    parser.add_argument("--fingerprint-drivers", "--ruby-drivers", type=Path, help="Signed Googlebook fingerprint package directory")
    parser.add_argument("--archive-keyring", type=Path)
    parser.add_argument("--base-receipt", type=Path)
    parser.add_argument("--installer-sha256")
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
         "-extract", "/boot/enzimos-live.img", stock,
         "-extract", "/enzimos/live.sfs", work / "live.sfs"])
    live_ramdisk.prepare(stock, work / "live.sfs")
    (work / "live.sfs").unlink()
    require(sha256(kernel) == KERNEL_HASH, "Unexpected kernel in ISO")
    installer_ui = args.installer_ui.resolve() if args.installer_ui else None
    if installer_ui:
        require(args.lapis_update_runtime, "Installer requires a verified runtime")
        require_regular(installer_ui)
        require(sha256(installer_ui) == args.installer_sha256, "Installer digest mismatch")
        require_regular(kit / "build/load_android_test")
    update_bundle = None
    if args.lapis_update_runtime:
        require(installer_ui is not None, "A lapis update runtime requires the installer")
        require(args.base_receipt and args.archive_keyring, "Missing base receipt or archive keyring")
        receipt_bytes = args.base_receipt.read_bytes()
        import hashlib
        require(hashlib.sha256(receipt_bytes).hexdigest() == BASE_RECEIPT_HASH, "Wrong base receipt")
        delta = json.loads(receipt_bytes)
        require(delta["iso"] == ISO_HASH and delta["files"] > 0, "Unverified base ISO")
        import receipt
        paths = delta["paths"]
        require(paths.keys() == update_runtime.BINARIES.keys() | {"scene"}
                and all(paths[k] == v for k, v in update_runtime.BINARIES.items())
                and Path(paths["scene"]).parent == Path(update_runtime.PLUGIN).parent
                and Path(paths["scene"]).match("scene-*.so")
                and delta["before"].keys() == {*receipt.CONFIG, receipt.MANIFEST, *paths.values()},
                "Unexpected base inventory")
        source = work / "verified-runtime"
        delta["packages"] = package_gate.extract(args.lapis_update_runtime, args.archive_keyring,
                                                  source, update_runtime.BINARIES)
        # The installed system refuses to start its service when it doesn't know a storage entry.
        from install import DATA_SUBVOLUMES
        for name in ("enzimos-system-backend", "enzimos-policy"):
            program = (source / name).read_bytes()
            require(all(path.encode() in program for path in DATA_SUBVOLUMES.values()),
                    f"{name} is older than the installer's storage layout")
        update_bundle = (source, {name: sha256(source / name) for name in delta["paths"]}, delta)
    require(not installer_ui or args.fingerprint_drivers, "Installation media requires signed fingerprint packages")
    drivers = []
    if args.fingerprint_drivers:
        require(update_bundle, "Fingerprint packages require installation media and an archive keyring")
        import factory
        for filename in factory.FINGERPRINT_PACKAGES:
            package = args.fingerprint_drivers.resolve() / filename
            signature = package.with_suffix(".zst.sig")
            require_regular(package)
            require_regular(signature)
            run(["gpgv", "--keyring", args.archive_keyring.resolve(), signature, package])
            metadata = subprocess.check_output(["bsdtar", "-xOf", package, ".PKGINFO"], text=True).splitlines()
            name, version, release, _ = filename.rsplit("-", 3)
            require(f"pkgname = {name}" in metadata and f"pkgver = {version}-{release}" in metadata
                    and "arch = x86_64" in metadata, "Unexpected fingerprint driver archive")
            drivers.extend((package, signature))
    files, packed = stage_initrd(stock, initrd, archive, installer_ui, kit, update_bundle, drivers)
    boot_set = build_boot_set(kernel, initrd, work, kit / "vendor", key, archive, run)
    payload = work / "payload.cpio" if packed else None
    parts = write_disk(output, iso, boot_set, gpt, payload)
    verify_disk(output, parts, ISO_HASH, KERNEL_HASH, CMDLINE, stock, boot_set, files, archive,
                args.installer_sha256, update_bundle, packed)
    revision = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip()
    require(not subprocess.check_output(["git", "-C", ROOT, "status", "--porcelain", "--", "."]),
            "Uncommitted board sources")
    digest = sha256(output)
    information = dict(
        board_revision=revision, installer_sha256=args.installer_sha256,
        image=output.name, sha256=digest, size=output.stat().st_size,
        iso_sha256=ISO_HASH, kernel_sha256=KERNEL_HASH,
        initramfs_sha256=sha256(initrd), cmdline=CMDLINE,
        partitions=parts, installer=bool(installer_ui), debug_ssh=False,
    )
    if update_bundle:
        information["board_delta"] = update_bundle[2]
        information["lapis_update_runtime_sha256"] = update_bundle[1]
    save_json(manifest, information, 0o644)
    with checksum.open("x") as sums:
        sums.write(f"{digest}  {output.name}\n")
    print(f"{output}\nSHA-256 {digest}")


if __name__ == "__main__":
    main()
