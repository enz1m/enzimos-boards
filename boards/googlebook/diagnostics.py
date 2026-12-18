#!/usr/bin/python3 -I
# SPDX-License-Identifier: MIT
"""Print an allowlisted Googlebook hardware summary. Never upload anything."""
import json
from pathlib import Path
import re
import subprocess

UNREADABLE = "unreadable"


def read(path):
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None


def command(*args):
    try:
        result = subprocess.run(args, capture_output=True, timeout=8, env={"LC_ALL": "C",
                                "PATH": "/usr/bin:/usr/sbin:/bin:/sbin"})
        if result.returncode == 0:
            return result.stdout.decode("utf-8")
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        pass
    return None


def ids(output, pattern):
    return sorted(re.findall(pattern, output, re.M)) if output is not None else UNREADABLE


# Restrict partition labels and type GUIDs to public factory values. Never
# export arbitrary labels, disk names, UUIDs, serials or mount locations.
LABELS = set("""userdata KERN-A super KERN-B ROOT-B KERN-C ROOT-C OEM ota_recovery_a
ota_recovery_b EFI-SYSTEM boot_a boot_b vbmeta_a vbmeta_b metadata init_boot_a
init_boot_b vendor_boot_a vendor_boot_b pvmfw_a pvmfw_b misc RWFW-A RWFW-B
recovery_a recovery_b desktop_security_persist desktop_security_storage frp_persist""".split())
TYPES = {
    "0fc63daf-8483-4772-8e79-3d69d8477de4",
    "88434509-d9d1-487d-b82c-15ef964cbd4b",
    "c12a7328-f81f-11d2-ba4b-00a0c93ec93b",
    "cab6e88e-abf3-4102-a07a-d4bb9be3c1d3",
}


def geometry(raw):
    try:
        disks = [row for row in json.loads(raw)["blockdevices"]
                 if re.fullmatch(r"nvme[0-9]+n[0-9]+", row["name"])]
        if len(disks) != 1:
            return UNREADABLE
        disk = disks[0]
        parts = []
        for row in disk["children"]:
            name, guid = row["partlabel"], row["parttype"]
            parts.append({"index": int(row["partn"]), "start_lba": int(row["start"]),
                          "size": int(row["size"]), "name": name if name in LABELS else "unknown",
                          "type_guid": guid if guid in TYPES else "unknown"})
        return {"disk_bytes": int(disk["size"]), "sector_bytes": int(disk["log-sec"]),
                "partitions": sorted(parts, key=lambda row: row["index"])}
    except (ValueError, KeyError, TypeError, OverflowError):
        return UNREADABLE


def summary(sys=Path("/sys"), proc=Path("/proc")):
    dmi = sys / "class/dmi/id"
    vendor = read(dmi / "sys_vendor")
    google = vendor == "Google"
    names = {"Lapis", "Moonstone", "Ruby", "Mica", "Quartz"}
    product = read(dmi / "product_name")
    board = read(dmi / "board_name")
    bios = read(dmi / "bios_version")
    firmware = "unknown" if None not in (vendor, product, bios) else UNREADABLE
    if (sys / "firmware/efi").is_dir():
        firmware = "EFI"
    elif google and product in names and bios and bios.startswith("Google_" + product + "."):
        firmware = "Google firmware, non-EFI (consistent with Depthcharge)"
    errors = command("dmesg", "--level=emerg,alert,crit,err")
    tags = "xe i915 drm sof snd soundwire cros_ec iwlwifi bluetooth nvme tpm acpi usb i2c".split()
    lines = errors.lower().splitlines() if errors is not None else []
    cards = read(proc / "asound/cards")
    codecs = "sof-soundwire sof-rt5682 sofrt5682 sofhdadsp HDA Intel HDMI USB-Audio".split()
    bar = sys / "class/chromeos/cros_ec/lightbar"
    segments = read(bar / "num_segments")

    def model(value):
        if value is None or vendor is None:
            return UNREADABLE
        return value if google and value in names else "unknown"

    return {
        "nvme_layout": geometry(command("lsblk", "--json", "--bytes", "--output",
                                        "NAME,SIZE,LOG-SEC,PARTN,START,PARTLABEL,PARTTYPE")),
        "vendor": UNREADABLE if vendor is None else "Google" if google else "other",
        "product": model(product),
        "board": model(board),
        "firmware": firmware,
        "pci_ids": ids(command("lspci", "-n"), r"^\S+ [0-9a-f]{4}: ([0-9a-f]{4}:[0-9a-f]{4})\b"),
        "usb_ids": ids(command("lsusb"), r"^Bus \d+ Device \d+: ID ([0-9a-f]{4}:[0-9a-f]{4})\b"),
        "audio_card_count": len(re.findall(r"^\s*\d+ \[", cards, re.M)) if cards is not None else UNREADABLE,
        "audio_tags": [tag for tag in codecs if tag.lower() in cards.lower()] if cards is not None else UNREADABLE,
        "four_segment_lightbar": segments == "4" if segments is not None else UNREADABLE,
        "error_lines": len(lines) if errors is not None else UNREADABLE,
        "errors_by_tag": {tag: sum(tag in line for line in lines)
                          for tag in tags} if errors is not None else UNREADABLE,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(summary(), indent=2))
    except Exception:
        raise SystemExit(1) from None
