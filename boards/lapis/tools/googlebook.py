# SPDX-License-Identifier: MIT
"""Compile board overlays for a shared Panther Lake live image."""
import json
from pathlib import Path

BOARDS = Path(__file__).resolve().parents[2]
SHARED = BOARDS / "googlebook"
PROFILES = {name: json.loads((BOARDS / name / "googlebook.json").read_text())
            for name in ("moonstone", "ruby")}


def modules():
    return sorted({module for profile in PROFILES.values() for module in profile["modules"]})


def add_overlays(add, files):
    prefix = "usr/lib/enzimos-lapis"
    add(SHARED / "detect.sh", f"{prefix}/detect.sh")
    add(SHARED / "diagnostics.py", f"{prefix}/root/usr/bin/googlebook-diagnostics", 0o100755)
    for name, profile in PROFILES.items():
        dest = f"{prefix}/{name}"
        add(BOARDS / name / "googlebook.json", f"{dest}/etc/enzimos-googlebook.json")
        units = "etc/systemd/system"
        add(SHARED / "graphics.service", f"{dest}/{units}/enzimos-lapis-graphics.service")
        for unit in ("enzimos-live-select", "enzimos-installer-ui"):
            path = f"{units}/{unit}.service.d/30-lapis.conf"
            add(BOARDS / "lapis/live/board" / path, f"{dest}/{path}")
        # Bind SOF explicitly after the Xe handoff so HDMI does not hold the framebuffer.
        conf = "blacklist xe\nblacklist snd_sof_pci_intel_ptl\n"
        if profile["hdr"]:
            raise ValueError("HDR output is not qualified for preview images")
        conf += "options snd_intel_dspcfg dsp_driver=3\n"
        conf += f'options snd_sof tplg_filename={profile["topology"]}\n'
        conf += f'options snd_sof_intel_hda_generic dmic_num={profile["dmics"]}\n'
        if "sdw_quirk" in profile:
            conf += f'options snd_soc_sof_sdw quirk={profile["sdw_quirk"]}\n'
        if profile["xe"]:
            conf += f'options xe {profile["xe"]}\n'
        files[f"{dest}/etc/modprobe.d"] = (0o40755, b"")
        files[f"{dest}/etc/modprobe.d/90-googlebook.conf"] = (0o100644, conf.encode())

        files[f"{dest}/etc/modules-load.d"] = (0o40755, b"")
        files[f"{dest}/etc/modules-load.d/googlebook.conf"] = (
            0o100644, ("\n".join(profile["runtime_modules"]) + "\n").encode())
        extra = BOARDS / name / "overlay"
        for path in sorted(extra.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                add(path, f"{dest}/{path.relative_to(extra)}")


def add_targets(add, files, runtime):
    for name, profile in PROFILES.items():
        add(BOARDS / name / "googlebook.json", f"{runtime}/{name}.json")
        target = f"{runtime}/target-{name}"
        shared = BOARDS / "lapis/installer/target"
        for path in sorted(shared.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                add(path, f"{target}/{path.relative_to(shared)}")
        prefix = f"usr/lib/enzimos-lapis/{name}/"
        for path, entry in list(files.items()):
            if path.startswith(prefix) and not path.endswith("/30-lapis.conf"):
                files[f"{target}/{path.removeprefix(prefix)}"] = entry
        mk = f"{target}/usr/lib/enzimos-lapis/mkinitcpio.conf"
        mode, body = files[mk]
        modules = " ".join(["vmd", *profile["modules"]]).encode()
        files[mk] = (mode, body.replace(b"MODULES=(", b"MODULES=(" + modules + b" ", 1))
        audio = f"{target}/etc/systemd/system/enzimos-lapis-audio.service"
        mode, body = files[audio]
        files[audio] = (mode, b"".join(line for line in body.splitlines(keepends=True)
                                      if not line.startswith(b"ExecCondition=")))
