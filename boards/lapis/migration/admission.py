#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Admit a native runtime transaction on a staged Depthcharge root.

The four runtime packages carry the board's update executables. A transaction that replaces
any of them must take the complete set from the board repository.
"""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys


SOURCE = "enzimos-lapis"
PACKAGES = {
    "enzimos-desktop-runtime",
    "enzimos-native-policy",
    "enzimos-native-runtime",
    "enzimos-system-backend",
}
CAPABILITY = "provides = enzimos-lapis-runtime-abi=1"
STAGER = "/usr/lib/enzimos-lapis/republisher/stage.py"
REVIEW = Path("/run/rolling-inputs/review.json")
CACHE = Path("/run/rolling-cache")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def trusted_file(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
            f"Unsafe file: {path}")
    return path


def json_file(path):
    path = trusted_file(path)
    require(path.stat().st_size <= 2 * 1024 * 1024, f"Document too large: {path}")
    return json.loads(path.read_bytes())


def board():
    dmi = Path("/sys/class/dmi/id")
    lapis = (dmi / "product_name").exists() and (dmi / "product_name").read_text().strip() == "Lapis"
    provider = Path("/etc/enzimos/boot-management.json")
    record = json_file(provider) if provider.exists() else None
    depthcharge = record == {"schema": 1, "provider": "depthcharge-android-v4"}
    marker = Path("/usr/lib/enzimos-lapis/installed-board")
    markers = [t for t in Path("/proc/cmdline").read_text().split() if t.startswith("enzimos.googlebook=")]
    if marker.exists() or markers:
        model = marker.read_text().strip()
        require(depthcharge and model in ("lapis", "moonstone", "ruby")
                and markers == [f"enzimos.googlebook={model}"] and subprocess.check_output(
            ["/usr/bin/bash", marker.with_name("detect.sh")], text=True).strip() == model,
            "Installed Googlebook and boot provider disagree")
        return True
    if not lapis and not depthcharge:
        return False
    require(lapis and depthcharge and (dmi / "sys_vendor").read_text().strip() == "Google"
            and not Path("/sys/firmware/efi").exists(), "Board and boot provider disagree")
    return True


def stage():
    subprocess.run([STAGER, "pre"], check=True)


def board_archive(package, version):
    candidates = list(CACHE.glob(f"{package}-{version}-*.pkg.tar.zst"))
    require(len(candidates) == 1, f"Missing reviewed archive: {package}-{version}")
    return candidates[0]


def review_versions(review):
    selected = {}
    for entry in review["packages"]:
        name = entry["name"]
        if name in PACKAGES:
            require(name not in selected and entry.get("repo") == SOURCE,
                    f"Runtime package must come from the board repository: {name}")
            selected[name] = entry["version"]
    require(selected.keys() == PACKAGES, "Stage all members of the runtime together")
    return selected


def admit():
    if not board():
        return
    stage()
    for package, version in review_versions(json_file(REVIEW)).items():
        metadata = subprocess.check_output(
            ["/usr/bin/bsdtar", "-xOf", board_archive(package, version), ".PKGINFO"], text=True)
        require(CAPABILITY in metadata.splitlines(), f"Missing board runtime capability: {package}")


def main():
    require(os.geteuid() == 0 and sys.argv[1:] == ["admit"], "Expected a root admission request")
    admit()


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Runtime admission: {error}")
