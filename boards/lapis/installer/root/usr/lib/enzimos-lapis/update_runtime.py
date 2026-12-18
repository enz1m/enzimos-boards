# SPDX-License-Identifier: MIT
"""Install the optional, build-specific Settings update runtime."""
import json
from pathlib import Path
import receipt


BINARIES = {
    "enzimos-system-backend": "usr/lib/enzimos-backend/enzimos-system-backend",
    "enzimos-policy": "usr/lib/enzimos-native/enzimos-policy",
    "enzimos-live-gate": "usr/lib/enzimos-native/enzimos-live-gate",
    "enzimos-rolling-transaction": "usr/lib/enzimos-native/enzimos-rolling-transaction",
    "enzimos-welcome": "usr/lib/enzimos-desktop/bin/enzimos-welcome",
    "enzimos-shell": "usr/lib/enzimos-desktop/bin/enzimos-shell",
    "enzimos-settings": "usr/lib/enzimos-desktop/bin/enzimos-settings",
}
PUBLISHER = ("build.py", "republish.py", "slots.py", "stage.py")
HOOKS = ("00-enzimos-lapis-stage.hook", "zz-enzimos-lapis-stage.hook")
UNITS = ("enzimos-lapis-confirm-update.service", "enzimos-lapis-confirm-update.timer")
ADMISSION = ("admission.py", "admission.hook")
BOARD_REPOSITORY = "enzimos-lapis"
TOOLS = ("lapis/cpio.py", "load_android_test", "vendor/avb/avbtool.py",
         "vendor/mkbootimg/mkbootimg.py", "vendor/mkbootimg/gki/generate_gki_certificate.py")


PLUGIN = "usr/lib/enzimos-desktop/compositor/shell-plugins/enzui-pointer-events.so"


def targets(root):
    link = root / PLUGIN
    target = link.readlink()
    if target.name != str(target) or not target.match("scene-*.so"):
        raise ValueError("Invalid scene provider link")
    return {**BINARIES, "scene": str(Path(PLUGIN).with_name(target.name))}


def install(source, root, put, chroot, before):
    from lapis.common import require, run, sha256

    bundle = source / "update-runtime"
    if not bundle.is_dir():
        return False
    expected = json.loads((bundle / "sha256.json").read_text())
    paths = targets(root)
    delta = json.loads((bundle / "delta.json").read_text())
    require(expected.keys() == paths.keys() and paths == delta["paths"], "Incomplete update runtime")
    before.update(receipt.capture(root, paths.values()))
    require({**before, receipt.MANIFEST: receipt.digest(root / receipt.MANIFEST)} == delta["before"],
            "Installed base differs from verified image")
    for name, relative in paths.items():
        target = root / relative
        require(target.is_file() and not target.is_symlink(),
                f"Expected an installed regular executable at {relative}")
        temporary = target.with_name(target.name + ".lapis-new")
        with temporary.open("xb") as stream:
            run(["zstd", "-dc", "--", bundle / (name + ".zst")], stdout=stream)
        require(sha256(temporary) == expected[name], f"Invalid update runtime binary {name}")
        with temporary.open("rb") as stream:
            require(stream.read(4) == b"\x7fELF", f"Not an executable: {name}")
        temporary.chmod(0o755)
        temporary.replace(target)
    receipt.refresh(root, before, delta["packages"])
    put(root, "usr/lib/enzimos-lapis/base-delta.json", (bundle / "delta.json").read_bytes())
    for name in TOOLS:
        relative = f"usr/lib/enzimos-lapis/{name}"
        put(root, relative, (source / name).read_bytes(), 0o755 if name == "load_android_test" else 0o644)
    for name in PUBLISHER:
        put(root, f"usr/lib/enzimos-lapis/republisher/{name}", (bundle / name).read_bytes(), 0o755)
    for name in HOOKS:
        put(root, f"etc/pacman.d/hooks/{name}", (bundle / name).read_bytes())
    for name in UNITS:
        put(root, f"etc/systemd/system/{name}", (bundle / name).read_bytes())
    chroot(root, "systemctl", "--root=/", "enable", "enzimos-lapis-confirm-update.timer")

    put(root, "etc/enzimos/boot-management.json", '{"schema":1,"provider":"depthcharge-android-v4"}\n')
    # The shared policy unit requires live-update-mode. Depthcharge uses a boot
    # management receipt instead. Resetting conditions also clears the live guard.
    put(root, "etc/systemd/system/enzimos-runtime-check.service.d/50-depthcharge.conf",
        "[Unit]\nConditionPathExists=\n"
        "ConditionPathExists=|/var/lib/enzimos-control/live-update-mode\n"
        "ConditionPathExists=|/etc/enzimos/boot-management.json\n"
        "ConditionKernelCommandLine=!enzimos.live-preview=1\n")
    put(root, "etc/enzimos/updates.json", '{"schema":1,"source":"rolling"}\n')
    repositories = root / "usr/share/enzimos/pacman-repositories.conf"
    policy = repositories.read_text()
    expected_policy = [
        row for name in ("enzimos-os", "enzimos") for row in
        (f"[{name}]", "SigLevel = Required TrustedOnly", "Server = https://packages.enzim.dev/$repo/$arch")
    ]
    require([row.strip() for row in policy.splitlines()
             if row.strip() and not row.lstrip().startswith("#")] == expected_policy,
            "The sealed enzimOS rolling repository configuration differs")
    # The board repository comes first, so Pacman takes the four runtime packages from it
    # while every other package follows the shared channel.
    board = (f"[{BOARD_REPOSITORY}]\nSigLevel = Required TrustedOnly DatabaseRequired\n"
             "Server = https://packages.enzim.dev/$repo/$arch\n\n")
    put(root, "etc/pacman.d/enzimos-lapis-repositories.conf",
        board + policy.replace("Required TrustedOnly", "Required TrustedOnly DatabaseRequired"))
    config = (root / "etc/pacman.conf").read_text()
    require(config.count("\n[core]\n") == 1 and "[enzimos]" not in config and "[enzimos-os]" not in config,
            "The sealed Pacman configuration differs")
    put(root, "etc/pacman.conf", config.replace("\n[core]\n",
        "\nInclude = /etc/pacman.d/enzimos-lapis-repositories.conf\n\n[core]\n", 1))

    # Until the first update the overlaid executables match the board packages. A transaction
    # that replaces them must install the complete runtime set from the board repository.
    for name in ADMISSION:
        put(root, f"usr/lib/enzimos-lapis/migration/{name}", (bundle / name).read_bytes(),
            0o755 if name.endswith(".py") else 0o644)
    put(root, "etc/pacman.d/hooks/02-enzimos-lapis-admission.hook", (bundle / "admission.hook").read_bytes())
    return True
