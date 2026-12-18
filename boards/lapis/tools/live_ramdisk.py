# SPDX-License-Identifier: MIT
"""Prepare the firmware display and defer installer payload reads until Linux."""
from pathlib import Path
import subprocess
import googlebook


def read_live(squashfs, path):
    body = subprocess.check_output(["unsquashfs", "-cat", squashfs, path])
    if not body:
        raise ValueError(f"Missing live input: {path}")
    return body


def module_files(squashfs, modules, names):
    def module_name(path):
        return Path(path).name.split(".ko")[0].replace("-", "_")

    builtin = read_live(squashfs, modules / "modules.builtin")
    needed = {module_name(name) for name in names}
    needed.difference_update(module_name(path) for path in builtin.decode().splitlines())
    selected = set()
    for line in read_live(squashfs, modules / "modules.dep").decode().splitlines():
        path, dependencies = line.split(":", 1)
        if module_name(path) in needed:
            needed.remove(module_name(path))
            selected.add(path)
            selected.update(dependencies.split())
    if needed:
        raise ValueError(f"Missing boot modules: {sorted(needed)}")
    return selected, builtin


def prepare(stock, squashfs):
    from lapis.cpio import archive, members

    data = stock.read_bytes()
    early, end = members(data)
    compressed = data[end:].lstrip(b"\0")
    if not compressed.startswith(b"\x28\xb5\x2f\xfd"):
        raise ValueError("Expected a zstd archive after early firmware")
    raw = subprocess.check_output(["zstd", "-dc"], input=compressed)
    main, end = members(raw)
    if any(raw[end:]):
        raise ValueError("Unexpected trailing ramdisk entries")

    # The ISO also supports independent rescue and update entry points. This
    # image runs only the live-root shell service before switching roots.
    main = {name: entry for name, entry in main.items()
            if not name.startswith(("usr/lib/enzimos-native/", "usr/lib/python",
                                    "usr/lib/libpython", "usr/bin/python"))}
    main["etc/plymouth/plymouthd.conf"] = (
        0o100644, b"[Daemon]\nTheme=enzimos\nDeviceScale=1\nShowDelay=0\n")
    dropin = "usr/lib/systemd/system/plymouth-start.service.d"
    main[dropin + "/10-firmware-display.conf"] = (
        0o100644, b"[Unit]\nAfter=systemd-modules-load.service\n")
    main["usr/bin/chvt"] = (0o100755, read_live(squashfs, "usr/bin/chvt"))
    main["usr/bin/setterm"] = (0o100755, read_live(squashfs, "usr/bin/setterm"))
    for directory in ("usr/share/terminfo", "usr/share/terminfo/l"):
        main[directory] = (0o40755, b"")
    term = "usr/share/terminfo/l/linux"
    main[term] = (0o100644, read_live(squashfs, term))
    intel = "kernel/x86/microcode/GenuineIntel.bin"
    patches = []
    for stepping in ("02", "03"):
        patch = read_live(squashfs, "usr/lib/firmware/intel-ucode/06-cc-" + stepping)
        if patch not in early[intel][1]:
            raise ValueError("CPU microcode differs from the boot archive")
        if patch not in patches:
            patches.append(patch)
    early[intel] = (early[intel][0], b"".join(patches))
    del early["kernel/x86/microcode/AuthenticAMD.bin"]

    index, = (Path(name) for name in main if name.endswith("/modules.dep.bin"))
    modules = index.parent
    config = "etc/modules-load.d/MODULES.conf"
    display = ["coreboot_table", "framebuffer_coreboot", "corebootdrm"]
    names = display + main[config][1].decode().split()
    main[config] = (0o100644, ("\n".join(names) + "\n").encode())
    names += ["xhci_pci", "usb_storage", "uas", "sd_mod", "ufshcd_pci", "nvme", "vmd", "i8042", "atkbd",
              "usbhid", "hid_generic", "cros_ec", "cros_ec_lpcs", "cros_ec_keyb",
              "intel_quicki2c", "hid_multitouch", "bochs", "virtio_gpu"]
    names += googlebook.modules()
    selected, builtin = module_files(squashfs, modules, names)
    # Xe must stay unloaded until the live root and its firmware are mounted.
    kept = {name: entry for name, entry in early.items()
            if not name.startswith(("usr/lib/firmware/", "usr/lib/modules/"))}
    root = stock.parent / "module-index"
    directory = root / "lib/modules" / modules.name
    directory.mkdir(parents=True)
    (directory / "modules.builtin").write_bytes(builtin)
    for name in ("modules.order", "modules.builtin.modinfo"):
        (directory / name).write_bytes(read_live(squashfs, modules / name))
    for relative in sorted(selected):
        path = modules / relative
        for parent in reversed(path.parents):
            if parent != Path("."):
                kept.setdefault(str(parent), (0o40755, b""))
        body = early[str(path)][1] if str(path) in early else read_live(squashfs, path)
        kept[str(path)] = (0o100644, body)
        dest = directory / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(body)
    subprocess.run(["depmod", "-b", root, modules.name], check=True)
    for name in main:
        if Path(name).parent == modules:
            main[name] = (main[name][0], (directory / Path(name).name).read_bytes())
    compressed = subprocess.check_output(["zstd", "-T2", "-19", "-c"], input=archive(main))
    stock.write_bytes(archive(kept) + compressed)


def split_payload(files, archive, payload):
    from lapis.common import sha256

    prefix = "usr/lib/enzimos-lapis/"
    packed = {path: files.pop(path) for path in list(files)
              if path.startswith(prefix + "installer/") and path.endswith(".zst")}
    payload.write_bytes(archive(packed))
    digest = sha256(payload)
    files[prefix + "payload.sha256"] = (0o100644, f"{digest}  payload.cpio\n".encode())
    files[prefix + "payload.size"] = (0o100644, f"{payload.stat().st_size}\n".encode())
    return packed
