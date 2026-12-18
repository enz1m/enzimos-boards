#!/usr/bin/python3 -I
# SPDX-License-Identifier: MIT
"""Print an allowlisted Googlebook hardware summary. Never upload anything."""
import json
from pathlib import Path
import re
import subprocess


def read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def command(*args):
    try:
        result = subprocess.run(args, capture_output=True, timeout=8, env={"LC_ALL": "C",
                                "PATH": "/usr/bin:/usr/sbin:/bin:/sbin"})
        if result.returncode == 0:
            return result.stdout.decode(errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def ids(output, pattern):
    return sorted(re.findall(pattern, output, re.M)) if output is not None else None


def summary(sys=Path("/sys"), proc=Path("/proc")):
    dmi = sys / "class/dmi/id"
    google = read(dmi / "sys_vendor") == "Google"
    names = {"Lapis", "Moonstone", "Ruby", "Mica", "Quartz"}
    product = read(dmi / "product_name")
    board = read(dmi / "board_name")
    bios = read(dmi / "bios_version")
    firmware = "unknown"
    if (sys / "firmware/efi").is_dir():
        firmware = "EFI"
    elif google and product in names and bios.startswith("Google_" + product + "."):
        firmware = "Google firmware, non-EFI (consistent with Depthcharge)"
    errors = command("dmesg", "--level=emerg,alert,crit,err")
    tags = "xe i915 drm sof snd soundwire cros_ec iwlwifi bluetooth nvme tpm acpi usb i2c".split()
    lines = errors.lower().splitlines() if errors is not None else []
    cards = read(proc / "asound/cards")
    codecs = "sof-soundwire sof-rt5682 sofrt5682 sofhdadsp HDA Intel HDMI USB-Audio".split()
    bar = sys / "class/chromeos/cros_ec/lightbar"
    return {
        "vendor": "Google" if google else "other or unknown",
        "product": product if google and product in names else "unknown",
        "board": board if google and board in names else "unknown",
        "firmware": firmware,
        "pci_ids": ids(command("lspci", "-n"), r"^\S+ [0-9a-f]{4}: ([0-9a-f]{4}:[0-9a-f]{4})\b"),
        "usb_ids": ids(command("lsusb"), r"^Bus \d+ Device \d+: ID ([0-9a-f]{4}:[0-9a-f]{4})\b"),
        "audio_card_count": len(re.findall(r"^\s*\d+ \[", cards, re.M)) if cards else None,
        "audio_tags": [tag for tag in codecs if tag.lower() in cards.lower()],
        "four_segment_lightbar": read(bar / "num_segments") == "4",
        "error_lines": len(lines) if errors is not None else None,
        "errors_by_tag": {tag: sum(tag in line for line in lines)
                          for tag in tags} if errors is not None else None,
    }


if __name__ == "__main__":
    print(json.dumps(summary(), indent=2))
