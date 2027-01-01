# SPDX-License-Identifier: MIT
"""Install the signed board runtime packages and update configuration."""
import json
from pathlib import Path
import shutil
import subprocess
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
PACKAGES = {
    "enzimos-desktop-runtime": "x86_64",
    "enzimos-native-runtime": "x86_64",
    "enzimos-native-policy": "any",
    "enzimos-system-backend": "any",
}
PUBLISHER = ("build.py", "republish.py", "slots.py", "stage.py")
HOOKS = ("00-enzimos-lapis-stage.hook", "zz-enzimos-lapis-stage.hook")
UNITS = ("enzimos-lapis-confirm-update.service", "enzimos-lapis-confirm-update.timer")
ADMISSION = ("admission.py", "admission.hook")
BOARD_REPOSITORY = "enzimos-lapis"
TOOLS = ("lapis/cpio.py", "load_android_test", "vendor/avb/avbtool.py",
         "vendor/mkbootimg/mkbootimg.py", "vendor/mkbootimg/gki/generate_gki_certificate.py")

# polkit owns /etc/polkit-1/rules.d as root:polkitd while enzimos-native-policy packages its
# rules beneath a root:root parent directory on the shared ISO as well.
ALLOWED_QKK_WARNINGS = {
    "warning: enzimos-native-policy: /etc/polkit-1/rules.d (GID mismatch)",
}


PLUGIN = "usr/lib/enzimos-desktop/compositor/shell-plugins/enzui-pointer-events.so"


def targets(root):
    link = root / PLUGIN
    target = link.readlink()
    if target.name != str(target) or not target.match("scene-*.so"):
        raise ValueError("Invalid scene provider link")
    return {**BINARIES, "scene": str(Path(PLUGIN).with_name(target.name))}


def package_filename(name, version):
    return f"{name}-{version}-{PACKAGES[name]}.pkg.tar.zst"


def verify_packages(root):
    """Gate the finished root: pacman -Qkk must report no mismatches for enzimos packages."""
    installed = subprocess.check_output(
        ["chroot", str(root), "pacman", "-Qq"], text=True).splitlines()
    enzimos = sorted(name for name in installed if name.startswith("enzimos"))
    if not enzimos:
        raise ValueError("No enzimos packages found in target root")
    result = subprocess.run(
        ["chroot", str(root), "pacman", "-Qkk", *enzimos],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    unexpected = []
    for line in result.stderr.splitlines():
        if not line.strip() or line in ALLOWED_QKK_WARNINGS:
            continue
        unexpected.append(line)
    for line in result.stdout.splitlines():
        if line.startswith("backup file: "):
            continue
        if line.endswith(", 0 altered files"):
            continue
        if line.startswith("enzimos-native-policy: ") and line.endswith(", 1 altered file"):
            if "warning: enzimos-native-policy: /etc/polkit-1/rules.d (GID mismatch)" in result.stderr.splitlines():
                continue
        unexpected.append(line)
    if unexpected:
        raise ValueError("Target package integrity mismatches:\n" + "\n".join(unexpected))


def install(source, root, put, chroot, before=None):
    from lapis.common import require, sha256

    bundle = source / "update-runtime"
    if not bundle.is_dir():
        return False
    expected = json.loads((bundle / "sha256.json").read_text())
    paths = targets(root)
    delta = json.loads((bundle / "delta.json").read_text())
    require(expected.keys() == paths.keys() and paths == delta["paths"], "Incomplete update runtime")
    require(delta["packages"].keys() == PACKAGES.keys(), "Incomplete board package receipt")
    if before is None:
        before = receipt.capture(root, receipt.CONFIG)
    before.update(receipt.capture(root, paths.values()))
    require({**before, receipt.MANIFEST: receipt.digest(root / receipt.MANIFEST)} == delta["before"],
            "Installed base differs from verified image")

    packages_dir = bundle / "packages"
    stage_dir = root / "run/enzimos-lapis-runtime"
    require(not stage_dir.exists(), "Stale board runtime staging directory")
    filenames = []
    for name in sorted(PACKAGES):
        entry = delta["packages"][name]
        filename = package_filename(name, entry["version"])
        archive = packages_dir / filename
        signature = packages_dir / (filename + ".sig")
        require(archive.is_file() and not archive.is_symlink(), f"Missing board package: {filename}")
        require(signature.is_file() and not signature.is_symlink(), f"Missing board signature: {filename}")
        require(sha256(archive) == entry["sha256"], f"Invalid board package digest: {filename}")
        filenames.append(filename)

    stage_dir.mkdir(mode=0o700)
    try:
        for filename in filenames:
            shutil.copyfile(packages_dir / filename, stage_dir / filename)
            shutil.copyfile(packages_dir / (filename + ".sig"), stage_dir / (filename + ".sig"))
        # The PC recovery publisher requires the PC native runtime. Lapis boots A/B slots.
        chroot(root, "pacman", "-R", "--noconfirm", "enzimos-recovery-env")
        chroot(root, "pacman", "-U", "--noconfirm",
               *(f"/run/enzimos-lapis-runtime/{filename}" for filename in filenames))
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)
        subprocess.run(["chroot", str(root), "gpgconf", "--homedir", "/etc/pacman.d/gnupg",
                        "--kill", "all"], check=False)

    installed_versions = {}
    for row in subprocess.check_output(
            ["chroot", str(root), "pacman", "-Q", *sorted(PACKAGES)], text=True).splitlines():
        name, version = row.split(" ", 1)
        installed_versions[name] = version
    for name, entry in delta["packages"].items():
        require(installed_versions.get(name) == entry["version"],
                f"Board package version mismatch for {name}")
    for name, relative in targets(root).items():
        target = root / relative
        require(target.is_file() and not target.is_symlink(),
                f"Expected an installed regular executable at {relative}")
        require(sha256(target) == expected[name], f"Invalid update runtime binary {name}")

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
