# SPDX-License-Identifier: MIT
"""Read back the final disk, including the signed boot payload and installer overlay."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_inventory(entries, builtin):
    require(entries.get("init") == (0o120777, b"usr/lib/systemd/systemd"), "Wrong init")
    for path in ("usr/share/terminfo/l/linux", "usr/lib/libncursesw.so.6",
                 "usr/lib/systemd/systemd", "usr/lib/enzimos-live/live-root.sh",
                 "usr/lib/enzimos-lapis/stage.sh", "usr/lib/plymouth/script.so",
                 "usr/lib/plymouth/renderers/drm.so", "usr/share/plymouth/themes/enzimos/enzimos.script",
                 "etc/systemd/system/emergency.service.d/50-boot-console.conf"):
        require(entries.get(path, (0, b""))[1], f"Missing boot file: {path}")
    for name in ("bash", "sh", "busybox", "chvt", "setterm", "plymouth", "plymouthd", "blkid", "mount",
                 "lsblk", "cp", "bsdtar", "sha256sum", "chroot", "touch", "udevadm", "seq"):
        mode, body = entries.get("usr/bin/" + name, (0, b""))
        require(mode & 0o111 and body, f"Missing boot executable: {name}")
    paths = [path for path in entries if path.startswith("usr/lib/modules/") and entries[path][1]]
    drivers = {Path(path).name.split(".ko")[0].replace("-", "_")
               for path in paths + builtin.splitlines() if ".ko" in path}
    required = set("coreboot_table framebuffer_coreboot corebootdrm xhci_pci usb_storage uas "
                   "sd_mod nvme vmd loop squashfs overlay i8042 atkbd usbhid hid_generic cros_ec "
                   "cros_ec_keyb cros_ec_lpcs cros_ec_proto matrix_keymap intel_quicki2c "
                   "intel_thc hid_multitouch".split())
    require(not required - drivers, f"Missing boot drivers: {sorted(required - drivers)}")


def verify_disk(image, parts, iso_hash, kernel_hash, cmdline, stock, boot_set, files, archive,
                installer_hash, updates, packed):
    from lapis.cpio import members

    names = ["ISO9660", "boot_a", "init_boot_a", "vendor_boot_a", "vbmeta_a", "misc"]
    if packed:
        names.append("ENZIMOS_PAYLOAD")
    require([part["name"] for part in parts] == names, "GPT layout")
    with image.open("rb") as stream:
        for index, part in enumerate(parts):
            stream.seek(512 * part["start_lba"])
            remaining = part["size"]
            actual = hashlib.sha256()
            while remaining:
                chunk = stream.read(min(remaining, 8 << 20))
                require(chunk, "Truncated partition")
                actual.update(chunk)
                remaining -= len(chunk)
            expected = iso_hash
            if index == 6:
                expected = hashlib.sha256(archive(packed)).hexdigest()
                prefix = "usr/lib/enzimos-lapis/"
                require(files[prefix + "payload.sha256"][1] == f"{expected}  payload.cpio\n".encode()
                        and int(files[prefix + "payload.size"][1]) == part["size"],
                        "Installer payload binding mismatch")
            elif index:
                with boot_set[index - 1].open("rb") as source:
                    expected = hashlib.file_digest(source, "sha256").hexdigest()
            require(actual.hexdigest() == expected, f"Partition mismatch: {part['name']}")

        def read(index, offset, length):
            require(offset + length <= parts[index]["size"], "Boot payload outside partition")
            stream.seek(parts[index]["start_lba"] * 512 + offset)
            return stream.read(length)

        boot, init, vendor = [read(i, 0, 4096) for i in (1, 2, 3)]
        for header in (boot, init):
            require(header[:8] == b"ANDROID!" and struct.unpack_from("<I", header, 40)[0] == 4,
                    "Expected Android boot v4")
        require(vendor[:8] == b"VNDRBOOT" and struct.unpack_from("<I", vendor, 8)[0] == 4,
                "Expected vendor boot v4")
        for raw, expected in ((boot[44:1580], cmdline), (init[44:1580], ""),
                              (vendor[28:2076], cmdline)):
            require(raw.rstrip(b"\0") == expected.encode() and b"debug_shell" not in raw,
                    "Unexpected boot arguments")
        kernel = read(1, 4096, struct.unpack_from("<I", boot, 8)[0])
        require(hashlib.sha256(kernel).hexdigest() == kernel_hash, "Unexpected kernel")
        ramdisk = read(2, 4096, struct.unpack_from("<I", init, 12)[0])
    prefix = stock.read_bytes()
    prefix += bytes(-len(prefix) % 4)
    require(ramdisk.startswith(prefix), "Unexpected stock ramdisk")
    overlay = ramdisk[len(prefix):]
    actual, _ = members(overlay)
    require(actual == files and archive(actual) == overlay, "Malformed or duplicate overlay entries")
    early, end = members(ramdisk)
    compressed = ramdisk[end:stock.stat().st_size].lstrip(b"\0")
    main, _ = members(subprocess.check_output(["zstd", "-dc"], input=compressed))
    builtin, = (stock.parent / "module-index/lib/modules").glob("*/modules.builtin")
    verify_inventory(early | main | actual, builtin.read_text())
    actual.update(packed)
    for path in actual:
        require(not any(term in path for term in ("authorized_keys", "sshd.service", "debug_shell",
                                                  "01-enzimos-lapis-runtime")), f"Forbidden entry: {path}")
    if installer_hash:
        root = "usr/lib/enzimos-lapis/installer/usr/lib/enzimos-lapis/"
        def unpack(name):
            body = actual[root + name + ".zst"][1]
            return subprocess.check_output(["zstd", "-dc"], input=body)
        require(hashlib.sha256(unpack("installer-ui")).hexdigest() == installer_hash, "Wrong installer")
        for path in ("install.py", "whole_disk.py", "lapis-512gb.json", "desktop-launcher-policy.py", "compositors.py", "fresh.py",
                     "target/etc/pacman.d/mirrorlist"):
            require(actual[root + path][1], f"Missing installer input: {path}")
        if updates:
            from update_runtime import ADMISSION, HOOKS, PACKAGES, PUBLISHER, UNITS
            base = root + "update-runtime/"
            for path in (*ADMISSION, *HOOKS, *PUBLISHER, *UNITS):
                require(actual[base + path][1], f"Missing runtime input: {path}")
            require(json.loads(actual[base + "delta.json"][1]) == updates[2], "Wrong board delta")
            require(json.loads(actual[base + "sha256.json"][1]) == updates[1], "Wrong runtime manifest")
            require(updates[2]["packages"].keys() == PACKAGES.keys(), "Incomplete board package receipt")
            for name, entry in updates[2]["packages"].items():
                filename = f"{name}-{entry['version']}-{PACKAGES[name]}.pkg.tar.zst"
                body = actual[base + "packages/" + filename][1]
                require(hashlib.sha256(body).hexdigest() == entry["sha256"],
                        f"Invalid board package: {filename}")
                require(actual[base + "packages/" + filename + ".sig"][1],
                        f"Missing board package signature: {filename}")
