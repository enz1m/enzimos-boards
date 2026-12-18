# SPDX-License-Identifier: MIT
"""Compile per-model preview overlays for a shared Panther Lake live image."""
import json
from pathlib import Path

BOARDS = Path(__file__).resolve().parents[2]
SHARED = BOARDS / "googlebook"
PREVIEWS = {name: json.loads((BOARDS / name / "googlebook.json").read_text())
            for name in ("moonstone", "ruby")}


def modules():
    return sorted({module for profile in PREVIEWS.values() for module in profile["modules"]})


def add_previews(add, files):
    prefix = "usr/lib/enzimos-lapis"
    add(SHARED / "detect.sh", f"{prefix}/detect.sh")
    add(SHARED / "diagnostics.py", f"{prefix}/root/usr/bin/googlebook-diagnostics", 0o100755)
    for name, profile in PREVIEWS.items():
        dest = f"{prefix}/{name}"
        add(BOARDS / name / "googlebook.json", f"{dest}/etc/enzimos-googlebook.json")
        units = "etc/systemd/system"
        add(SHARED / "graphics.service", f"{dest}/{units}/enzimos-lapis-graphics.service")
        for unit in ("enzimos-live-select", "enzimos-installer-ui"):
            path = f"{units}/{unit}.service.d/30-lapis.conf"
            add(BOARDS / "lapis/live/board" / path, f"{dest}/{path}")
        # Keep SOF unbound until the board's calibration and UCM are qualified.
        conf = "blacklist xe\nblacklist snd_sof_pci_intel_ptl\n"
        if profile["hdr"]:
            raise ValueError("HDR output is not qualified for preview images")
        conf += f'options snd_sof tplg_filename={profile["topology"]}\n'
        if profile["xe"]:
            conf += f'options xe {profile["xe"]}\n'
        files[f"{dest}/etc/modprobe.d"] = (0o40755, b"")
        files[f"{dest}/etc/modprobe.d/90-googlebook.conf"] = (0o100644, conf.encode())
