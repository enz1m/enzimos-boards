#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Install the sealed enzimOS system image into a reviewed Googlebook layout."""
from contextlib import ExitStack
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
import whole_disk

from lapis.boot import build_set
from lapis.common import output, require, run, save_json, sha256
from lapis.cpio import archive
from lapis.gpt import read_gpt
from slot import confirmation_id, publish_tables, read_region, slot_state, vm_partition, write_region, unchanged
import update_runtime
import fresh
import factory
import receipt
from compositors import configure as configure_compositors

HERE = Path(__file__).parent
STATE = Path("/run/enzimos-lapis")
MEDIA = Path("/run/enzimos-live/media/enzimos")
LOWER = Path("/run/enzimos-live/lower")
KERNEL = "7.3.11-arch1-2"
KERNEL_HASH = "9a11541559fae300004c654b53be8e4ce95555870b36f5068267eb94cad45d19"
SYSTEM_HASH = "1b80f01ea1771008c75737f47cdfc6ae6c14e9e4a250f8292673032a09760fad"
OFFLINE_METADATA = {
    "flatpak/apps.txt": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "flatpak/flathub.flatpakrepo": "3371dd250e61d9e1633630073fefda153cd4426f72f4afa0c3373ae2e8fea03a",
    "flatpak-enzimos/apps.txt": "7ebaa041bcbc1181f496996e9de4f6be974a0671c571c63ea64252c5a326a323",
    "flatpak-enzimos/enzim.flatpakrepo": "17540b0694cfb206e6b4858788bdced3fbac5062a335aba9fef6f7e0eee902bd",
}
MAPPER = "enzimos-crypt"
STORAGE_WRITE_STARTED = "ENZIMOS_INSTALL_STORAGE_STATE write-started"
MIB = 1024**2
LINUX_DATA = "0fc63daf-8483-4772-8e79-3d69d8477de4"
ANDROID_VBMETA = "88434509-d9d1-487d-b82c-15ef964cbd4b"
CHROMEOS_RWFW = "cab6e88e-abf3-4102-a07a-d4bb9be3c1d3"
EFI_SYSTEM = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
REQUIRED_TYPES = {
    **{f"{role}_{slot}": LINUX_DATA for slot in ("a", "b")
       for role in ("boot", "init_boot", "vendor_boot", "recovery", "ota_recovery")},
    **{f"vbmeta_{slot}": ANDROID_VBMETA for slot in ("a", "b")},
    **{name: LINUX_DATA for name in
       ("misc", "metadata", "super", "userdata", "KERN-A", "KERN-B", "KERN-C", "ROOT-B", "ROOT-C")},
    "RWFW-A": CHROMEOS_RWFW,
    "RWFW-B": CHROMEOS_RWFW,
    "EFI-SYSTEM": EFI_SYSTEM,
}
# Room for the pinned kernel, empty generic ramdisk, and the 31 MiB initramfs
# budget, with page padding and the AVB hash footer.
BOOT_MIN_BYTES = {"boot": 18 * MIB, "init_boot": MIB, "vendor_boot": 32 * MIB, "vbmeta": 64 * 1024}
PROBE_ERRORS = (OSError, RuntimeError, subprocess.SubprocessError, UnicodeError)
SUBVOLUMES = {
    "enzimos-root": "/",
    "enzimos-home": "/home",
    "enzimos-control": "/var/lib/enzimos-control",
    "enzimos-authority": "/etc/pacman.d/gnupg",
    "enzimos-swap": "/swap",
}
# Data every system copy shares: an update's new copy has only the root.
DATA_SUBVOLUMES = {
    "enzimos-var-tmp": "/var/tmp",
    "enzimos-var-cache": "/var/cache",
    "enzimos-var-log": "/var/log",
    "enzimos-vm-images": "/var/lib/libvirt/images",
    "enzimos-machines": "/var/lib/machines",
    "enzimos-docker": "/var/lib/docker",
    "enzimos-containerd": "/var/lib/containerd",
    "enzimos-containers": "/var/lib/containers",
}
SUBVOLUME_MODES = {
    "enzimos-control": 0o700,
    "enzimos-authority": 0o700,
    "enzimos-vm-images": 0o711,
    "enzimos-machines": 0o700,
    "enzimos-docker": 0o710,
    "enzimos-containerd": 0o700,
    "enzimos-containers": 0o700,
}
SHARED_FLATPAK = "/var/lib/enzimos-control/flatpak-system"
BOOT_PACKAGES = (
    "linux", "linux-lts", "linux-firmware*", "intel-ucode", "amd-ucode",
    "mkinitcpio*", "cryptsetup", "device-mapper", "systemd*", "kmod", "glibc",
    "util-linux*", "btrfs-progs", "kbd", "busybox", "zstd", "sof-firmware",
    "enzimos-native-policy", "enzimos-native-runtime", "enzimos-system-backend",
    "enzimos-installer", "enzimos-updates", "enzimos-updates-runtime",
    "enzimos-desktop-runtime", "enzimos-recovery-env",
)


def line(message):
    print(f"==> {message}", flush=True)


def identity(path):
    return (path / "diskseq").read_text().strip()


def board():
    probe = subprocess.run(["/usr/bin/bash", HERE / "detect.sh"], text=True, stdout=subprocess.PIPE)
    model = probe.stdout.strip()
    require(probe.returncode == 0 and model in ("lapis", *factory.MODELS),
            "Googlebook identity unavailable or contradictory. " + factory.HELP)
    return model


def live():
    require(os.geteuid() == 0 and os.uname().release == KERNEL and
            output(["findmnt", "-n", "-o", "FSTYPE", "--mountpoint", "/"]) == "overlay" and
            output(["findmnt", "-n", "-o", "FSTYPE", "--mountpoint", LOWER]) == "squashfs",
            "Boot the lapis installer USB first")


@dataclass(frozen=True)
class Target:
    path: Path
    seq: str
    size: int
    gpt: object
    model: str = "lapis"
    plan: object = None

    @property
    def parts(self):
        return {part["name"]: part for part in self.gpt.partitions()}

    @property
    def trial(self):
        return "a" if self.plan else factory.inactive(self.parts)

    @property
    def images(self):
        return [f"{role}_{self.trial}" for role in factory.ROLES]

    def review(self):
        result = {"disk": str(self.path), "seq": self.seq,
                  "gpt_sha256": hashlib.sha256(self.gpt.primary + self.gpt.secondary).hexdigest()}
        result.update(model=self.model, trial=self.trial, **self.plan.review())
        return result


def inspect(path, model, candidates):
    require(re.fullmatch(rf"/dev/{whole_disk.DISK.pattern}", str(path)) and
            not path.is_symlink() and stat.S_ISBLK(path.stat().st_mode),
            "Expected an internal storage device")
    node = Path("/sys/class/block") / path.name
    seq = identity(node)
    device = whole_disk.internal(node)
    size = int(output(["blockdev", "--getsize64", path]))
    with path.open("rb") as stream:
        plan = whole_disk.plan(stream.fileno(), size, model, device)
    target = Target(path, seq, size, plan.gpt, model, plan)
    parts = target.parts
    for name, guid in REQUIRED_TYPES.items():
        require(name in parts, f"Missing partition {name}")
        require(parts[name]["type_guid"] == guid, f"Unexpected type GUID for {name}")
    candidates.append(path)
    validate_layout(parts)
    medium = output(["findmnt", "-n", "-o", "SOURCE", "--mountpoint", MEDIA.parent])
    require(str(path) not in output(["lsblk", "-snro", "PATH", medium]).splitlines(),
            "The live installation medium cannot be the target")
    require(not output(["lsblk", "-nro", "MOUNTPOINTS", path]), "The target has mounted volumes")
    require(not any(list(p.joinpath("holders").iterdir()) for p in node.iterdir()
                    if (p / "partition").is_file()) and not list((node / "holders").iterdir()),
            "The target has active storage holders")

    require(identity(node) == seq, "Disk changed during discovery")
    return target


def validate_layout(parts):
    for slot in ("a", "b"):
        partition = vm_partition(parts, slot)
        require(partition["type_guid"] == LINUX_DATA, f"Unexpected type GUID for {partition['name']}")
        for role, minimum in BOOT_MIN_BYTES.items():
            name = f"{role}_{slot}"
            size = parts[name]["size"]
            require(size >= minimum, f"Partition {name} is smaller than {minimum // 1024} KiB")
            require(size % 4096 == 0, f"Partition {name} size is not a multiple of 4096 bytes")
    require(parts["userdata"]["size"] >= 64 * 1024**3, "userdata smaller than 64 GiB")
    for name in ("vbmeta_a", "vbmeta_b"):
        line(f"Planned {name}: " + json.dumps(slot_state(parts[name]["attributes"])))


def publish_probe(path, report):
    # Stage in a private directory so the service's restrictive umask can stay in effect.
    with tempfile.TemporaryDirectory(dir=STATE) as directory:
        staged = Path(directory) / path.name
        save_json(staged, report, mode=0o644)
        staged.chmod(0o644)
        staged.replace(path)


def discover(model):
    if model in factory.MODELS:
        require((HERE / f"target-{model}/usr/lib/enzimos-lapis/mkinitcpio.conf").is_file(),
                "Missing installed Googlebook profile. " + factory.HELP)
    accepted, candidates, failures = [], [], []
    for path in sorted(Path("/dev").iterdir()):
        if whole_disk.DISK.fullmatch(path.name):
            try:
                whole_disk.internal(Path("/sys/class/block") / path.name)
            except PROBE_ERRORS:
                continue
            try:
                accepted.append(inspect(path, model, candidates))
            except PROBE_ERRORS as error:
                message = f"{path}: {error}"
                print(message, file=sys.stderr)
                failures.append(message)
    require(len(candidates) <= 1, "Multiple internal disks found: " +
            ", ".join(map(str, candidates)) + ". " + factory.HELP)
    require(len(accepted) == 1 and not failures,
            ("; ".join(failures) or "Expected one fixed internal PCIe NVMe or UFS disk with 512-byte sectors") + ". " + factory.HELP)
    if model in ("lapis", "ruby"):
        for package in factory.FINGERPRINT_PACKAGES:
            archive = HERE / "fingerprint-drivers" / package
            require(archive.is_file() and archive.with_suffix(".zst.sig").is_file(),
                    "Fingerprint support requires installer media built with --fingerprint-drivers. " + factory.HELP)
    return accepted[0]


def probe():
    reviewed = STATE / "target.json"
    refusal = STATE / "refusal.json"
    reviewed.unlink(missing_ok=True)
    refusal.unlink(missing_ok=True)
    try:
        live()
        publish_probe(reviewed, discover(board()).review())
    except PROBE_ERRORS as error:
        print(f"Googlebook installation unavailable: {error}", file=sys.stderr)
        reason = str(error)
        if factory.HELP not in reason:
            reason += ". " + factory.HELP
        publish_probe(refusal, {"reason": reason})


def keyboard_config(entry):
    layout, _, variant = entry.partition("(")
    if entry in ("ru", "ua"):
        layout = "us," + layout
    options = {"XkbModel": "chromebook", "XkbLayout": layout}
    if variant:
        options["XkbVariant"] = ("," if "," in layout else "") + variant.removesuffix(")")
    if "," in layout:
        options["XkbOptions"] = "grp:alt_shift_toggle"
    return ('Section "InputClass"\n    Identifier "system-keyboard"\n    MatchIsKeyboard "on"\n'
            + "".join(f'    Option "{key}" "{value}"\n' for key, value in options.items())
            + "EndSection\n")


def install_recovery_key(device, passphrase, recovery):
    """Put the recovery key in slot 1, marked as the other installer and the unlock prompts know it."""
    with os.fdopen(os.memfd_create("enzimos-recovery-key"), "wb") as key:
        key.write(recovery)
        key.flush()
        run(["cryptsetup", "luksAddKey", "--batch-mode", "--key-file", "-", "--new-keyfile", f"/proc/self/fd/{key.fileno()}",
             "--new-key-slot", "1", "--pbkdf", "argon2id", "--pbkdf-memory", "524288", "--iter-time", "2000", device],
            input=passphrase, pass_fds=(key.fileno(),))
    token = {"type": "systemd-recovery", "keyslots": ["1"], "enzimos-key": "6x4"}
    run(["cryptsetup", "token", "import", "--json-file", "-", device], input=json.dumps(token).encode())
    run(["cryptsetup", "open", "--type", "luks2", "--test-passphrase", "--key-slot", "1", "--key-file", "-", device],
        input=recovery)


def answers():
    fields = {
        "PARTITION_MODE", "PARTITION_PLAN", "DISK", "DISK_SEQUENCE", "ERASE_CONFIRM",
        "HOSTNAME", "USER", "FULLNAME", "ENCRYPT", "VERIFY_MEDIA", "TIMEZONE", "LOCALE",
        "KEYMAP", "XKB_LAYOUT", "FINISH", "PASSWORD", "PASSPHRASE", "RECOVERY_KEY",
    }
    raw = sys.stdin.buffer.read(8193)
    require(0 < len(raw) <= 8192 and raw.endswith(b"\n"), "Invalid installer answers length")
    settings = {}
    try:
        entries = raw.decode().split("\n")[:-1]
    except UnicodeDecodeError:
        raise RuntimeError("Installer answers must be UTF-8") from None
    for number, entry in enumerate(entries, 1):
        name, sep, body = entry.partition("=")
        key = name.removeprefix("ENZIMOS_")
        require(sep and name.startswith("ENZIMOS_") and key in fields,
                f"Unknown or malformed installer answer on line {number}")
        require(key not in settings, f"Duplicate installer answer ENZIMOS_{key}")
        require(all(ord(c) >= 32 and ord(c) != 127 for c in body),
                f"ENZIMOS_{key} contains a control character")
        settings[key] = body
    missing = fields - settings.keys()
    require(not missing, "Missing installer answers: " + ", ".join(sorted(missing)))
    require(settings["PARTITION_MODE"] == "googlebook-whole", "ENZIMOS_PARTITION_MODE requires whole-disk erase confirmation")
    require(not settings["PARTITION_PLAN"], "ENZIMOS_PARTITION_PLAN must be empty")
    require(settings["ERASE_CONFIRM"] == "yes", "ENZIMOS_ERASE_CONFIRM must be yes")
    require(settings["ENCRYPT"] == "yes", "ENZIMOS_ENCRYPT must be yes for Googlebook LUKS2")
    require(settings["VERIFY_MEDIA"] in {"yes", "no"}, "ENZIMOS_VERIFY_MEDIA must be yes or no")
    require(settings["FINISH"] == "reboot", "ENZIMOS_FINISH must be reboot")
    require(re.fullmatch(rf"/dev/{whole_disk.DISK.pattern}", settings["DISK"]), "Invalid ENZIMOS_DISK")
    require(re.fullmatch(r"[1-9][0-9]*", settings["DISK_SEQUENCE"]), "Invalid ENZIMOS_DISK_SEQUENCE")
    for key, pattern in {
        "USER": r"[a-z_][a-z0-9_-]{0,31}",
        "HOSTNAME": r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?",
        "LOCALE": r"[a-z]{2,3}_[A-Z]{2}\.UTF-8",
        "KEYMAP": r"[a-zA-Z0-9_-]{1,32}",
        "XKB_LAYOUT": r"(?:us,)?[a-z0-9_]{2,12}(?:\([a-zA-Z0-9_-]{1,32}\))?",
        "TIMEZONE": r"[a-zA-Z0-9_+-]+(?:/[a-zA-Z0-9_+-]+)*",
    }.items():
        require(re.fullmatch(pattern, settings[key]), f"Invalid ENZIMOS_{key}")
    require(settings["USER"] not in {"root", "greeter", "nobody", "enzimos-live"},
            "ENZIMOS_USER is reserved")
    require(0 < len(settings["FULLNAME"].encode()) <= 256, "Invalid ENZIMOS_FULLNAME length")
    require(":" not in settings["FULLNAME"], "ENZIMOS_FULLNAME cannot contain a colon")
    require(0 < len(settings["PASSWORD"].encode()) <= 511, "Invalid ENZIMOS_PASSWORD length")
    require(0 < len(settings["PASSPHRASE"].encode()) <= 1000, "Invalid ENZIMOS_PASSPHRASE length")
    require(re.fullmatch(r"[A-HJKMNP-UW-Z34679]{4}(?:-[A-HJKMNP-UW-Z34679]{4}){5}", settings["RECOVERY_KEY"]) and
            settings["RECOVERY_KEY"] != settings["PASSPHRASE"], "Invalid ENZIMOS_RECOVERY_KEY")
    require((Path("/usr/share/zoneinfo") / settings["TIMEZONE"]).is_file(), "Unknown ENZIMOS_TIMEZONE")
    return settings


def part_identity(target):
    part = target.parts["userdata"]
    sep = "p" if target.path.name[-1].isdigit() else ""
    path = Path(f"{target.path}{sep}{part['index']}")
    node = Path("/sys/class/block") / path.name
    require(not path.is_symlink() and stat.S_ISBLK(path.stat().st_mode) and
            os.makedev(*map(int, (node / "dev").read_text().split(":"))) == path.stat().st_rdev and
            node.resolve().parent.name == target.path.name and
            int((node / "partition").read_text()) == part["index"] and
            int((node / "start").read_text()) == part["start_lba"] and
            int(output(["blockdev", "--getsize64", path])) == part["size"],
            "The kernel userdata partition differs from the reviewed GPT. " + factory.HELP)
    return path


def check_device(fd, target):
    node = Path("/sys/class/block") / target.path.name
    require(board() == target.model and identity(node) == target.seq and
            whole_disk.internal(node) == target.plan.device and
            int((node / "size").read_text()) * 512 == target.size and
            not target.path.is_symlink() and stat.S_ISBLK(os.fstat(fd).st_mode) and
            os.fstat(fd).st_rdev == target.path.stat().st_rdev ==
            os.makedev(*map(int, (node / "dev").read_text().split(":"))),
            "Internal storage or board identity changed. " + factory.HELP)


def check_storage(fd, target, userdata):
    check_device(fd, target)
    require(part_identity(target) == userdata, "Storage identity changed. " + factory.HELP)
    unchanged(fd, target.gpt)


def boot_regions(target, fd):
    pending = []
    for name in target.images:
        part = target.parts[name]
        pending.append((name, part["start_lba"] * 512, part["size"]))
    pending += [
        ("gpt-backup", target.size - len(target.gpt.secondary), len(target.gpt.secondary)),
        ("gpt-primary", 0, len(target.gpt.primary)),
        ("misc", target.parts["misc"]["start_lba"] * 512, 512),
    ]
    baseline = {name: (offset, read_region(fd, offset, size)) for name, offset, size in pending}
    require(baseline["misc"][1][:32].split(b"\0", 1)[0] in (b"", b"boot-recovery"),
            "Unexpected Googlebook misc boot command. " + factory.HELP)
    return baseline


def mkdir_parents(path):
    if not path.exists():
        mkdir_parents(path.parent)
        path.mkdir(mode=0o755)
        path.chmod(0o755)


def restore_link(path, destination):
    mkdir_parents(path.parent)
    path.unlink(missing_ok=True)
    path.symlink_to(destination)


def put(root, relative, body, mode=0o644):
    path = root / relative
    mkdir_parents(path.parent)
    if isinstance(body, bytes):
        path.write_bytes(body)
    else:
        path.write_text(body)
    path.chmod(mode)


def mount(cleanup, root, source, *args):
    mkdir_parents(root)
    run(["mount", *args, source, root])
    cleanup.callback(run, ["umount", root])


def mount_options(name):
    limits = ",nodev,nosuid" if name in ("enzimos-var-tmp", "enzimos-vm-images") else ""
    return f"subvol={name},compress=zstd:1,noatime{limits}"


def filesystem_table(filesystem):
    rows = "".join(f"UUID={filesystem} {dest} btrfs {mount_options(name)} 0 0\n"
                   for name, dest in {**SUBVOLUMES, **DATA_SUBVOLUMES}.items())
    # The policy accepts only this exact Flatpak line.
    return (rows + f"{SHARED_FLATPAK} /var/lib/flatpak none "
            "bind,x-systemd.requires-mounts-for=/var/lib/enzimos-control 0 0\n"
            "/swap/swapfile none swap defaults 0 0\n")


def populate(cleanup, root, mapped, filesystem, luks, settings, model):
    line("installing the offline package set")
    run(["mount", "-t", "btrfs", "-o", "subvolid=5", mapped, root])
    try:
        for name in (*SUBVOLUMES, *DATA_SUBVOLUMES):
            run(["btrfs", "subvolume", "create", root / name])
            if name in SUBVOLUME_MODES:
                (root / name).chmod(SUBVOLUME_MODES[name])
    finally:
        run(["umount", root])
    for name, relative in {**SUBVOLUMES, **DATA_SUBVOLUMES}.items():
        dest = root / relative.lstrip("/")
        mount(cleanup, dest, mapped, "-t", "btrfs", "-o", mount_options(name))
    flatpak = root / SHARED_FLATPAK.lstrip("/")
    mkdir_parents(flatpak)
    mount(cleanup, root / "var/lib/flatpak", flatpak, "--bind")
    run(["rsync", "-aHAX", "--numeric-ids", "--one-file-system", f"{LOWER}/", f"{root}/"])
    for directory in ("var/lib/enzimos-control", "etc/pacman.d/gnupg"):
        (root / directory).chmod(0o700)
    for name in ("dev", "proc", "sys"):
        mount(cleanup, root / name, Path("/") / name, "--bind")
    mount(cleanup, root / "run", "tmpfs", "-t", "tmpfs", "-o", "mode=0755,nosuid,nodev")
    configure_target(root, filesystem, luks, settings, model)


def chroot(root, *args, **kwargs):
    run(["chroot", root, *args], **kwargs)


def configure_target(root, filesystem, luks, settings, model):
    line("setting up the desktop")
    overlay = "target" if model == "lapis" else f"target-{model}"
    shutil.copytree(HERE / overlay, root, dirs_exist_ok=True)
    runtime = root / "usr/lib/enzimos-lapis"
    shutil.copytree(HERE / "licenses", root / "usr/share/licenses/enzimos-lapis", dirs_exist_ok=True)
    mkdir_parents(runtime / "lapis")
    for name in ("slot.py", "confirm-slot.py", "lapis/__init__.py", "lapis/common.py", "lapis/gpt.py"):
        shutil.copyfile(HERE / name, runtime / name)
    for name in ("detect.sh", "factory.py", "whole_disk.py"):
        shutil.copyfile(HERE / name, runtime / name)
    shutil.copytree(HERE / "layouts", runtime / "layouts")
    put(root, "usr/lib/enzimos-lapis/installed-board", model + "\n")
    for service in ("greetd", "fprintd", "enzimos-lapis-graphics", "enzimos-lapis-audio",
                    "enzimos-lapis-sleep-check", "enzimos-lapis-confirm-slot", "enzimos-lapis-confirm-update"):
        put(root, f"etc/systemd/system/{service}.service.d/05-googlebook.conf",
            "[Unit]\nRequires=googlebook-identity.service\nAfter=googlebook-identity.service\n")
    if model != "lapis":
        (root / "etc/modules-load.d/googlebook.conf").rename(runtime / "modules.conf")
    if model == "moonstone":
        codec = "usr/share/alsa/ucm2/sof-soundwire/rt721.conf"
        text = (root / codec).read_text()
        # Match only the speaker clause. The mic uses the same unanchored regex.
        pattern = 'Regex "(rt721(-sdca)?)"'
        head, sep, tail = text.rpartition(pattern)
        if sep and tail.lstrip().startswith('String "${var:SpeakerCodec1}"'):
            put(root, codec, head + 'Regex "^(rt721(-sdca)?)$"' + tail)
    (root / "usr/lib/enzimos-lapis/boot-package-hold.sh").chmod(0o755)
    (root / "usr/lib/enzimos-lapis/check-first-boot.sh").chmod(0o755)
    (root / "usr/lib/systemd/system-sleep/enzimos-lapis").chmod(0o755)
    put(root, "etc/fstab", filesystem_table(filesystem))
    put(root, "etc/enzimos/storage.json", json.dumps({
        "filesystem_uuid": filesystem,
        "root_subvol": "enzimos-root",
        "home_subvol": "enzimos-home",
        "authority_subvol": "enzimos-authority",
        "control_subvol": "enzimos-control",
        "data_subvols": {dest: name for name, dest in DATA_SUBVOLUMES.items()},
    }) + "\n")
    # PAM carries these settings into the user's compositor as well as the greeter.
    environment = root / "etc/environment"
    with environment.open("a") as stream:
        stream.write("\nAQ_NO_MODIFIERS=1\nAQ_NO_ATOMIC=1\n")
    environment.chmod(0o644)
    before = receipt.capture(root, receipt.CONFIG)
    has_board_runtime = (HERE / "update-runtime").is_dir()
    if not has_board_runtime:
        run([sys.executable, HERE / "desktop-launcher-policy.py", root])
    crypttab = f"{MAPPER} UUID={luks} none luks,x-initrd.attach\n"
    put(root, "etc/crypttab", crypttab, 0o600)
    put(root, "etc/crypttab.initramfs", crypttab, 0o600)
    put(root, "etc/plymouth/plymouthd.conf", "[Daemon]\nTheme=enzimos\nShowDelay=0\n")
    if not has_board_runtime:
        configure_compositors(root)
    put(root, "etc/hostname", settings["HOSTNAME"] + "\n")
    put(root, "etc/locale.conf", f"LANG={settings['LOCALE']}\n")
    put(root, "etc/vconsole.conf", f"KEYMAP={settings['KEYMAP']}\n")
    put(root, "etc/locale.gen", f"{settings['LOCALE']} UTF-8\n")
    put(root, "etc/X11/xorg.conf.d/00-keyboard.conf", keyboard_config(settings["XKB_LAYOUT"]))
    restore_link(root / "etc/localtime", f"/usr/share/zoneinfo/{settings['TIMEZONE']}")
    restore_link(root / "etc/resolv.conf", "/run/systemd/resolve/stub-resolv.conf")
    chroot(root, "locale-gen")
    conf = root / "etc/pacman.conf"
    put(root, "etc/pacman.conf", multilib_text(conf.read_text()))
    try:
        chroot(root, "pacman-key", "--init")
        chroot(root, "pacman-key", "--populate", "archlinux", "enzimos")
        if model in ("lapis", "ruby"):
            shutil.copytree(HERE / "fingerprint-drivers", root / "run/fingerprint-drivers")
            chroot(root, "pacman", "-U", "--noconfirm", "--needed",
                   *(f"/run/fingerprint-drivers/{name}" for name in factory.FINGERPRINT_PACKAGES))
        if not update_runtime.install(HERE, root, put, chroot, before):
            restore_link(root / "etc/systemd/system/enzimos-live-adopt-lock.service", "/dev/null")
            configure_update_hold(root)
    finally:
        chroot(root, "gpgconf", "--homedir", "/etc/pacman.d/gnupg", "--kill", "all")
    user = settings["USER"]
    chroot(root, "useradd", "-m", "-u", "1000", "-U", "-G", "wheel",
           "-s", "/bin/bash", "-c", settings["FULLNAME"], "--", user)
    chroot(root, "chpasswd", input=(user + ":" + settings.pop("PASSWORD") + "\n").encode())
    chroot(root, "passwd", "-l", "root")
    chroot(root, "btrfs", "filesystem", "mkswapfile", "--size", "1024m", "/swap/swapfile")
    for name, dest in (("root", "/"), ("home", "/home")):
        chroot(root, "snapper", "--no-dbus", "-c", name, "create-config", dest)
    for name in ("greetd.service", "systemd-resolved.service", "NetworkManager.service",
                 "bluetooth.service", "enzimos-lapis-confirm-slot.timer",
                 "enzimos-lapis-sleep-check.service"):
        chroot(root, "systemctl", "--root=/", "enable", name)
    chroot(root, "systemctl", "--root=/", "set-default", "graphical.target")
    chroot(root, "systemctl", "--root=/", "--global", "enable",
           "enzimos-activity.service", "enzui-center.service")
    # The stock first-boot recovery login needs its own EFI recovery publisher.
    for name in ("20-enzimos-recovery.conf", "30-enzimos-recovery-login.conf"):
        restore_link(root / "etc/systemd/system/greetd.service.d" / name, "/dev/null")
    for name in ("enzimos-archive-enroll.service",
                 "enzimos-recovery-image.service", "enzimos-recovery-env-publish.service",
                 "enzimos-recovery-session-state.service", "enzimos-recovery-mode.service",
                 "enzimos-generation-retention.service", "enzimos-generation-retention.timer",
                 "enzimos-rolling-confirm.service", "systemd-boot-update.service"):
        restore_link(root / "etc/systemd/system" / name, "/dev/null")
    write_ai_first_boot_marker(root)
    fresh.desktop(root, put, chroot)
    if has_board_runtime:
        update_runtime.verify_packages(root)
    fresh.copy_network(root)


def write_ai_first_boot_marker(root):
    if (root / "usr/lib/systemd/system/enzimos-ai-hardware-setup.service").is_file():
        put(root, "etc/enzimos/ai-components-first-boot.json",
            '["enzimos-openvino","enzimos-openvino-gpu","enzimos-openvino-npu"]\n')


def multilib_text(config):
    """Enable the multilib repository, as the PC installer does: the system image carries lib32 packages."""
    old = "#[multilib]\n#Include = /etc/pacman.d/mirrorlist"
    enabled = "[multilib]\nInclude = /etc/pacman.d/mirrorlist"
    headers = sum(1 for row in config.splitlines() if row.strip() in ("[multilib]", "#[multilib]"))
    require(headers == 1, "Ambiguous multilib repository")
    if enabled in config:
        return config
    require(config.count(old) == 1, "Unsupported multilib repository configuration")
    return config.replace(old, enabled, 1)


def configure_update_hold(root):
    conf = root / "etc/pacman.conf"
    config = conf.read_text()
    require(config.count("[options]\n") == 1, "Unexpected pacman configuration")
    conf.write_text(config.replace("[options]\n", "[options]\nIgnorePkg = " +
                                   " ".join(BOOT_PACKAGES) + "\n", 1))
    triggers = "".join(f"Target = {name}\n" for name in BOOT_PACKAGES)
    put(root, "etc/pacman.d/hooks/00-enzimos-lapis-hold.hook",
        "[Trigger]\nOperation = Install\nOperation = Upgrade\nOperation = Remove\n"
        "Type = Package\n" + triggers +
        "\n[Trigger]\nOperation = Install\nOperation = Upgrade\nOperation = Remove\n"
        "Type = Path\nTarget = boot/*\nTarget = usr/lib/modules/*\n"
        "\n[Action]\nDescription = Googlebook boot packages are held\nWhen = PreTransaction\n"
        "Exec = /usr/lib/enzimos-lapis/boot-package-hold.sh\nAbortOnFail\n")
    note = (root / "usr/lib/enzimos-lapis/boot-hold.txt").read_text()
    put(root, "etc/motd.d/60-enzimos-lapis", note)
    put(root, "etc/xdg/autostart/enzimos-lapis-update-notice.desktop",
        "[Desktop Entry]\nType=Application\nName=Googlebook update notice\n"
        "Exec=notify-send --app-name=enzimOS \"Googlebook boot packages are held\" "
        "\"Kernel and native updates need a qualified lapis boot publisher.\"\n")


def stage_apps(cleanup, root):
    line("installing apps")
    media = root / "run/enzimos-offline"
    mount(cleanup, media, MEDIA, "--bind")
    # The pinned stock medium predates the enzim remote name and keeps the
    # descriptor's earlier file name; switch it when the stock pin moves.
    for remote, dirname, descriptor in [
        ("flathub", "flatpak", "flathub.flatpakrepo"),
        ("enzim", "flatpak-enzimos", "enzim.flatpakrepo"),
    ]:
        source = f"/run/enzimos-offline/{dirname}"
        apps = (MEDIA / dirname / "apps.txt").read_text().splitlines()
        require(all(re.fullmatch(r"[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_-]+)+", app)
                                   for app in apps), "Unexpected offline app identifiers")
        chroot(root, "flatpak", "remote-add", "--system", "--if-not-exists", "--from",
               "--no-authenticator-install", remote, f"{source}/{descriptor}")
        if remote == "flathub":
            chroot(root, "flatpak", "remote-modify", "--system",
                   "--collection-id=org.flathub.Stable", remote)
        if apps:
            chroot(root, "flatpak", "install", "--system", "--noninteractive",
                   "--sideload-repo", f"{source}/repo", remote,
                   *(f"app/{app}/x86_64/stable" for app in apps))
        collection = "org.flathub.Stable" if remote == "flathub" else "dev.enzim.Apps"
        refs = MEDIA / dirname / "repo/refs/mirrors" / collection
        for app in apps:
            verify_deployment(root, remote, refs, f"app/{app}/x86_64/stable")
    extensions = {}
    for dirname in ("flatpak", "flatpak-enzimos"):
        refs = MEDIA / dirname / "repo/refs/mirrors/org.flathub.Stable"
        for extension in ("GL.default", "VAAPI.Intel"):
            folder = refs / f"runtime/org.freedesktop.Platform.{extension}/x86_64"
            for branch in sorted(folder.glob("*")):
                require(re.fullmatch(r"[0-9]+[.][0-9]+(?:-extra)?", branch.name),
                        "Invalid graphics branch")
                ref = branch.relative_to(refs).as_posix()
                if ref in extensions:
                    require(extensions[ref].read_bytes() == branch.read_bytes(),
                            "Conflicting offline graphics refs")
                    continue
                extensions[ref] = branch
                chroot(root, "flatpak", "install", "--system", "--noninteractive", "--no-related",
                       "--no-deps", "--sideload-repo", f"/run/enzimos-offline/{dirname}/repo",
                       "flathub", ref)
                verify_deployment(root, "flathub", refs, ref)
    require(any(".GL.default/" in ref for ref in extensions), "Missing offline graphics")
    chroot(root, "systemctl", "--root=/", "enable", "enzimos-initial-flatpak-triggers.service")


def verify_deployment(root, remote, refs, ref):
    expected = (refs / ref).read_text().strip()
    require(re.fullmatch("[a-f0-9]{64}", expected), "Invalid offline commit")
    for field, value in (("origin", remote), ("commit", expected)):
        actual = subprocess.check_output(["chroot", root, "flatpak", "info", "--system",
                                          "--show-" + field, ref], text=True)
        require(actual.strip() == value, f"Unexpected {field} for {ref}")


def early_microcode(root):
    fields = dict(tuple(part.strip() for part in row.split(":", 1))
                  for row in Path("/proc/cpuinfo").read_text().split("\n\n", 1)[0].splitlines()
                  if ":" in row)
    if fields.get("vendor_id") != "GenuineIntel":
        return b""
    name = "-".join(f"{int(fields[key]):02x}" for key in ("cpu family", "model", "stepping"))
    microcode = root / "usr/lib/firmware/intel-ucode" / name
    if not microcode.is_file():
        return b""
    return archive({"kernel": (0o40755, b""), "kernel/x86": (0o40755, b""),
                    "kernel/x86/microcode": (0o40755, b""),
                    "kernel/x86/microcode/GenuineIntel.bin": (0o100644, microcode.read_bytes())})


def prepare_boot(root, target, luks, baseline, scratch):
    line("installing the boot loader")
    kernel = root / f"usr/lib/modules/{KERNEL}/vmlinuz"
    require(sha256(kernel) == KERNEL_HASH, "The installed kernel differs from the qualified kernel")
    initrd = root / "boot/initramfs-linux.img"
    compressed = root / "boot/.initramfs-lapis.zst"
    shutil.copyfile(kernel, root / "boot/vmlinuz-linux")
    chroot(root, "mkinitcpio", "-k", KERNEL, "-c", "/usr/lib/enzimos-lapis/mkinitcpio.conf",
           "-g", "/boot/.initramfs-lapis.zst")
    # Apply early microcode for this CPU before the compressed root archive.
    with initrd.open("wb") as stream, compressed.open("rb") as source:
        stream.write(early_microcode(root))
        shutil.copyfileobj(source, stream)
    compressed.unlink()
    require(initrd.stat().st_size <= 31 * 1024**2, "Initramfs exceeds the factory vendor_boot budget")
    cmdline = (
        f"enzimos.googlebook={target.model} enzimos.lapis-slot-{target.trial}={luks} root=/dev/mapper/{MAPPER} rootfstype=btrfs "
        "rootflags=subvol=enzimos-root rw lsm=landlock,lockdown,yama,integrity,apparmor,bpf "
        "rd.systemd.gpt_auto=no systemd.gpt_auto=no "
        "modprobe.blacklist=xe,snd_sof_pci_intel_ptl snd_intel_dspcfg.dsp_driver=3 "
        "snd_intel_sdw_acpi.sdw_link_mask=0xF mem_sleep_default=s2idle console=tty0 panic=30 "
        "quiet splash plymouth.ignore-serial-consoles loglevel=2 rd.systemd.show_status=error "
        "systemd.show_status=error vt.global_cursor_default=0 fbcon=vc:2-63,nodefer"
    )
    put(root, "etc/kernel/cmdline", cmdline + "\n")
    control = root / "var/lib/enzimos-control/lapis"
    control.mkdir(mode=0o700)
    put(root, f"usr/lib/enzimos-lapis/layouts/{target.model}-{target.size}.json",
        json.dumps(whole_disk.profile(target.plan)) + "\n")
    # The toolkit always emits *_a names. This is the long-lived signing key directory.
    candidate = control / "slot-a"
    manifest = build_set(kernel, initrd, cmdline, candidate, HERE / "vendor", installed=True,
                         sizes={f"{role}_a": target.parts[f"{role}_{target.trial}"]["size"]
                                for role in factory.ROLES}, kernel_sha256=KERNEL_HASH)
    primary, secondary = whole_disk.arm(target.gpt)
    update = {}
    checksums = {row["name"]: row["sha256"] for row in manifest["images"]}
    for role, name in zip(factory.ROLES, target.images):
        body = (candidate / f"{role}_a.img").read_bytes()
        require(factory.check_header(role, body, candidate=True)
                and hashlib.sha256(body).hexdigest() == checksums[f"{role}_a"],
                f"Invalid candidate {role}")
        update[name] = body
    update.update({"gpt-primary": primary, "gpt-backup": secondary,
                   "misc": bytes(32) + baseline["misc"][1][32:]})
    fixture = scratch / "loader-fixture.img"
    with fixture.open("xb") as stream:
        stream.truncate(target.size)
        for name, body in update.items():
            stream.seek(baseline[name][0])
            stream.write(body)
    with fixture.open("rb") as stream:
        staged = read_gpt(stream, target.size)
    save_json(control / "trial.json", {"luks": luks, "model": target.model, "slot": target.trial,
                                       "gpt": confirmation_id(staged, target.trial),
                                       "images": {name: hashlib.sha256(update[name]).hexdigest()
                                                  for name in target.images},
                                       "userdata": target.parts["userdata"]["partuuid"]})
    result = subprocess.run([HERE / "load_android_test", "-b", "1", fixture],
                            cwd=scratch, capture_output=True, text=True)
    (control / "loader.log").write_text(result.stdout + result.stderr)
    require(result.returncode == 0 and "vb2api_load_kernel() returned 0" in result.stdout
            and target.parts[f"vbmeta_{target.trial}"]["partuuid"] in result.stdout
            and "Write(1, 1)" in result.stdout and f"Write({target.size // 512 - 1}, 1)" in result.stdout,
            "The depthcharge loader refused the installed boot set")
    # Copy the validated sizes and hashes alongside the key and previous boot regions.
    save_json(control / "target.json", target.review())
    line("depthcharge accepted the installed boot set")
    return update


def publish_boot(fd, target, baseline, update):
    require(identity(Path("/sys/class/block") / target.path.name) == target.seq,
            "Install disk was replaced")
    for name, (offset, previous) in baseline.items():
        require(read_region(fd, offset, len(previous)) == previous, f"Original {name} changed")
    # Publish the selector only after payload readback. Slot B is reserved for updates.
    for name in (*target.images, "misc"):
        offset, previous = baseline[name]
        body = update[name]
        require(len(previous) == len(body), f"Invalid publication length for {name}")
        require(read_region(fd, offset, len(previous)) == previous, f"Original {name} changed")
        check_device(fd, target)
        unchanged(fd, target.gpt)
        write_region(fd, offset, body)
    for name in target.images:
        offset, previous = baseline[name]
        require(read_region(fd, offset, len(previous)) == update[name], f"{name} read-back failed")
    publish_tables(fd, target.gpt, update["gpt-primary"], update["gpt-backup"],
                   check=lambda: check_device(fd, target))


def cleanup_scratch(scratch):
    # A busy target may remain mounted after an error. Never traverse it.
    for name in ("loader-fixture.img", "loaded-ramdisk.img"):
        (scratch / name).unlink(missing_ok=True)
    (scratch / "target").rmdir()
    scratch.rmdir()


def require_fresh_attempt():
    if (STATE / "storage-write-started").exists():
        print(STORAGE_WRITE_STARTED, flush=True)
        raise RuntimeError("The previous installation attempt may have changed the disk")


def mark_storage_write_started():
    with (STATE / "storage-write-started").open("x"):
        pass
    print(STORAGE_WRITE_STARTED, flush=True)


def install():
    live()
    model = board()
    require_fresh_attempt()
    settings = answers()
    reviewed = json.loads((STATE / "target.json").read_text())
    require(settings["DISK"] == reviewed["disk"], "ENZIMOS_DISK differs from the reviewed Googlebook")
    require(settings["DISK_SEQUENCE"] == reviewed["seq"],
            "ENZIMOS_DISK_SEQUENCE differs from the reviewed Googlebook")
    target = discover(model)
    require(target.review() == reviewed, "The disk layout changed after review. " + factory.HELP)
    require(not (Path("/dev/mapper") / MAPPER).exists(), "The root mapper already exists")
    if settings["VERIFY_MEDIA"] == "yes":
        require(sha256(MEDIA / "live.sfs") == SYSTEM_HASH, "Offline system image checksum differs")
    for path, digest in OFFLINE_METADATA.items():
        require(sha256(MEDIA / path) == digest, f"Offline application metadata differs: {path}")
    username = settings["USER"]
    with (LOWER / "etc/passwd").open() as stream:
        require(not any(row.split(":")[0] == username for row in stream),
                "The account name is reserved by the system image")
    with ExitStack() as cleanup:
        fd = os.open(target.path, os.O_RDWR | os.O_SYNC | os.O_NOFOLLOW)
        cleanup.callback(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(os.fstat(fd).st_rdev == target.path.stat().st_rdev and discover(board()).review() == reviewed,
                "The opened internal target changed. " + factory.HELP)
        line("Replacing the internal partition table. There is no fallback slot.")
        check_device(fd, target)
        mark_storage_write_started()
        whole_disk.apply(fd, target.plan, lambda: check_device(fd, target))
        fcntl.ioctl(fd, 0x125f)  # BLKRRPART, while the whole-disk lock is held
        userdata = part_identity(target)
        check_storage(fd, target, userdata)
        baseline = boot_regions(target, fd)
        with ExitStack() as storage:
            scratch = Path(tempfile.mkdtemp(dir=STATE))
            root = scratch / "target"
            root.mkdir()
            storage.callback(cleanup_scratch, scratch)
            luks = str(uuid.uuid4())
            line("creating the enzimOS layout")
            secret = settings.pop("PASSPHRASE").encode()
            check_storage(fd, target, userdata)
            run(["cryptsetup", "luksFormat", "--type", "luks2", "--batch-mode", "--uuid", luks,
                 "--label", "enzimOS", "--pbkdf", "argon2id", "--pbkdf-memory", "524288",
                 "--iter-time", "2000", "--key-file", "-", userdata], input=secret)
            check_storage(fd, target, userdata)
            install_recovery_key(userdata, secret, settings.pop("RECOVERY_KEY").encode())
            check_storage(fd, target, userdata)
            run(["cryptsetup", "open", "--key-file", "-", userdata, MAPPER], input=secret)
            del secret
            storage.callback(run, ["cryptsetup", "close", MAPPER])
            mapped = Path("/dev/mapper", MAPPER)
            slaves = Path("/sys/class/block", mapped.resolve(strict=True).name, "slaves")
            require([node.name for node in slaves.iterdir()] == [userdata.name], "Wrong mapper device")
            check_storage(fd, target, userdata)
            run(["mkfs.btrfs", "-f", "-L", "enzimOS", mapped])
            filesystem = output(["blkid", "-s", "UUID", "-o", "value", mapped])
            populate(storage, root, mapped, filesystem, luks, settings, model)
            stage_apps(storage, root)
            update = prepare_boot(root, target, luks, baseline, scratch)
            os.sync()
        check_storage(fd, target, userdata)
        require(output(["cryptsetup", "luksUUID", userdata]) == luks, "New encrypted volume changed")
        publish_boot(fd, target, baseline, update)
        os.sync()
    print(f"ENZIMOS_INSTALL_PASS Googlebook slot {target.trial.upper()} verified", flush=True)


def main():
    os.umask(0o077)
    STATE.mkdir(mode=0o755, exist_ok=True)
    STATE.chmod(0o755)
    if sys.argv[1:] == ["--probe"]:
        probe()
    elif len(sys.argv) == 1:
        with (STATE / "install.lock").open("a") as lock:
            # Keep one inode for every attempt so concurrent callers contend on the same lock.
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Another Googlebook installation is running") from None
            install()
    else:
        raise RuntimeError("Unknown installer invocation")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Googlebook installation stopped: {error}", file=sys.stderr)
        sys.exit(1)
