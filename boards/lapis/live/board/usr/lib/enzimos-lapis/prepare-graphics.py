# SPDX-License-Identifier: MIT
"""Prepare the panel before audio or the compositor can hold references to Xe."""
import os
from pathlib import Path
import subprocess
import time

XE = Path("/sys/module/xe")


def modprobe(*args, check=True):
    subprocess.run(["modprobe", *args], check=check, timeout=30)


def framebuffer_ready():
    try:
        # A render node alone can appear before the panel has a framebuffer.
        return (Path("/sys/class/graphics/fb0/name").read_text().strip() == "xedrmfb"
                and any(node.is_char_device() for node in Path("/dev/dri").glob("renderD*")))
    except FileNotFoundError:
        return False


def panel_ready():
    # Keep the reload workaround if the first probe leaves the panel disabled.
    for panel in Path("/sys/class/drm").glob("card*-eDP-*"):
        try:
            if ((panel / "device/device/driver").resolve() == Path("/sys/bus/pci/drivers/xe")
                    and (panel / "status").read_text().strip() == "connected"
                    and (panel / "enabled").read_text().strip() == "enabled"):
                return True
        except FileNotFoundError:
            continue
    return False


def wait_for_display():
    # Keep the original settling interval on live media and unfamiliar layouts.
    if os.environ.get("ENZIMOS_LAPIS_XE_READY") != "1":
        time.sleep(2)
        return False
    for _ in range(40):
        if framebuffer_ready():
            return True
        time.sleep(0.05)
    return False


def main():
    if XE.exists():
        raise RuntimeError("Xe loaded before lapis display preparation")

    modprobe("-a", "coreboot_table", "framebuffer_coreboot", "corebootdrm", check=False)
    modprobe("xe")
    ready = wait_for_display()
    if ready and panel_ready():
        print("lapis: internal panel ready on first Xe probe")
        return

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
    # Normal module removal waits for driver teardown. Never force it.
    if not ready or XE.exists():
        time.sleep(1)
    modprobe("xe")
    if not any(Path("/dev/dri").glob("renderD*")):
        raise RuntimeError("Xe reload did not expose a render node")
    print("lapis: Xe reinitialized before compositor startup")


if __name__ == "__main__":
    main()
