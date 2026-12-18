# SPDX-License-Identifier: MIT
"""Fresh target desktop defaults and active network profiles."""
import configparser
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import uuid

DEFAULTS = ("etc/UPower/UPower.conf", "etc/xdg/autostart/org.fcitx.Fcitx5.desktop")
SERVICES = ("cups.socket", "avahi-daemon.service", "ipp-usb.service")


def desktop(root, put, chroot):
    for name in DEFAULTS:
        source = root / "usr/share/enzimos/desktop-defaults" / name
        data = source.read_bytes()
        if not data or (name.endswith(".desktop") and b"Hidden=true" not in data.splitlines()):
            raise ValueError(f"Invalid desktop default: {name}")
        put(root, name, data)
        if (root / name).read_bytes() != data:
            raise ValueError(f"Desktop default was not installed: {name}")
    # The packaged CUPS file is root:lp 0640. The policy editor accepts
    # only root-private or public files. Preserve the package access after editing.
    cups = root / "etc/cups/cupsd.conf"
    info = cups.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o640):
        raise ValueError("Unexpected packaged CUPS configuration")
    cups.chmod(0o600)
    os.chown(cups, 0, 0)
    try:
        subprocess.run(["/usr/lib/enzimos-native/enzimos-policy", "desktop", "setup-everyday",
                        "--root", root], check=True)
    finally:
        os.chown(cups, 0, info.st_gid)
        cups.chmod(0o640)
    chroot(root, "cupsd", "-t")
    chroot(root, "systemctl", "--root=/", "enable", *SERVICES)
    for service in SERVICES:
        chroot(root, "systemctl", "--root=/", "is-enabled", service)


def profile(text, active):
    parsed = configparser.ConfigParser(interpolation=None, strict=True, delimiters=("=",))
    parsed.read_string(text)
    if not parsed.has_section("connection"):
        return None
    section = parsed["connection"]
    if section.get("type") not in ("wifi", "ethernet", "802-11-wireless", "802-3-ethernet"):
        return None
    identifier = str(uuid.UUID(section["uuid"]))
    if identifier not in active:
        return None
    lines = text.splitlines()
    if not section.get("zone"):
        inside = False
        for index, line in enumerate(lines):
            if line.strip().startswith("["):
                inside = line.strip() == "[connection]"
                if inside and "zone" not in section:
                    lines.insert(index + 1, "zone=enzimos-trusted")
                    break
            elif inside and line.partition("=")[0].strip() == "zone":
                lines[index] = "zone=enzimos-trusted"
                break
    return identifier, ("\n".join(lines) + "\n").encode()


def copy_network(root):
    result = subprocess.run(["nmcli", "--wait", "25", "-g", "UUID", "connection", "show", "--active"],
                            stdout=subprocess.PIPE, timeout=35, text=True)
    if result.returncode:
        return
    active = {str(uuid.UUID(line)) for line in result.stdout.splitlines()}
    dest = root / "etc/NetworkManager/system-connections"
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    if dest.is_symlink() or any(dest.iterdir()):
        raise ValueError("Expected empty network profile directory")
    dest.chmod(0o700)
    selected = {}
    for base in (Path("/etc/NetworkManager/system-connections"),
                 Path("/run/NetworkManager/system-connections")):
        for path in base.glob("*.nmconnection"):
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_gid or info.st_nlink != 1
                        or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 65536):
                    continue
                data = stream.read(65537)
            if len(data) > 65536 or b"\0" in data:
                raise ValueError("Invalid network profile")
            item = profile(data.decode(), active)
            if item:
                identifier, body = item
                if selected.setdefault(identifier, body) != body:
                    raise ValueError("Conflicting active network profiles")
    for identifier, body in selected.items():
        target = dest / f"enzimos-{identifier}.nmconnection"
        with tempfile.NamedTemporaryFile(dir=dest) as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
            os.link(stream.name, target)
        if target.read_bytes() != body or stat.S_IMODE(target.stat().st_mode) != 0o600:
            raise ValueError("Network profile verification failed")
