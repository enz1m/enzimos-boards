# SPDX-License-Identifier: MIT
"""Release the first Xe framebuffer and load Xe again before DRM clients start."""
from pathlib import Path
import subprocess
import time

XE = Path("/sys/module/xe")


def modprobe(*args, check=True):
    subprocess.run(["modprobe", *args], check=check, timeout=30)


def main():
    if XE.exists():
        raise RuntimeError("Xe loaded before lapis display preparation")

    modprobe("-a", "coreboot_table", "framebuffer_coreboot", "corebootdrm", check=False)
    modprobe("xe")
    time.sleep(2)
    drm = [str(node) for node in Path("/dev/dri").glob("*") if node.is_char_device()]
    if not drm or subprocess.run(["fuser", *drm], timeout=5).returncode != 1:
        raise RuntimeError("DRM nodes are missing or already in use")

    for console in Path("/sys/class/vtconsole").glob("vtcon*"):
        bind = console / "bind"
        if "frame buffer" in (console / "name").read_text() and bind.read_text().strip() == "1":
            bind.write_text("0\n")

    for _ in range(40):
        if (XE / "refcnt").read_text().strip() == "0":
            break
        time.sleep(0.25)
    else:
        raise RuntimeError("Xe is still referenced after framebuffer release")

    modprobe("-r", "xe")
    time.sleep(1)
    modprobe("xe")
    if not any(Path("/dev/dri").glob("renderD*")):
        raise RuntimeError("Xe reload did not expose a render node")
    print("lapis: Xe reinitialized before compositor startup")


if __name__ == "__main__":
    main()
